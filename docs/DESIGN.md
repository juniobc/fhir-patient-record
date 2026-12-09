# Design notes

## Why a search-index table instead of JSON queries

FHIR search is defined over *search parameters* (token, string, date, reference, quantity...),
each with its own matching rules. Querying the JSON document directly (`jsonb_path_query`) ties the
implementation to PostgreSQL and makes rules such as "a `Period` matches a date range" or "token
`system|code`" awkward. Instead each write extracts typed rows into `fhir_search_index`:

| column(s) | used by |
|---|---|
| `system`, `code`, `text/text_norm` | token (`system|code`, `:text`), string (`text_norm` is lower-cased, accent-folded) |
| `date_low`, `date_high` | date/`Period`: every value is a range (`2024-03` = the whole month); prefixes become range comparisons |
| `num` (+ `system/code` = unit) | quantity / number (implied precision: `5.4` matches `[5.35, 5.45)`) |
| `ref_type`, `ref_id` | reference search, chaining, `_has`, `_include`, `_revinclude`, referential-integrity checks on delete |

Each criterion is a correlated `EXISTS` sub-query, so AND/OR/`:not`/`:missing`, chaining and
reverse chaining compose as ordinary SQL. The same code path runs on SQLite (tests, local use) and
PostgreSQL (JSONB for the documents, indexed lookup columns for search).

Trade-off: writes do more work (delete + insert of index rows), and search parameters are an
explicit table in `fhir/searchparams.py` rather than being loaded from the FHIR package. Adding a
parameter is one line; changing one requires a re-index (a one-liner over `fhir_resource`).

## Versioning

* `fhir_resource` holds the current version; `fhir_resource_history` is append-only with
  `(type, id, version)` as primary key – a concurrent writer that loses the race hits the key and
  gets `409`, never a silent overwrite.
* Updates lock the row (`SELECT … FOR UPDATE` on PostgreSQL), compare `If-Match`, and are skipped
  entirely when the content did not change (no phantom versions).
* Deletes are soft: the row stays (`410 Gone` on read), history gets a `DELETE` entry without a
  resource, the search index is cleared, and `PUT` may resurrect with the next version number.

## Where authorisation happens

`FhirService` is the single choke-point. Routes, Bundle entries, `$everything`, `$summary`,
`$deidentify` all call it; it asks `AccessPolicy` for a decision **with the patient the data belongs to**
(`ResourceRow.patient_id`, computed from the compartment definition at write time). Searches use the
policy's SQL restriction instead of post-filtering, so `total`, paging and `_include` are consistent
and nothing is fetched just to be discarded.

## Consent

`AccessPolicy` reads active `Consent` resources (status `active`, period covering now):

| situation | `opt-out` (default) | `opt-in` |
|---|---|---|
| no consent | permit | **deny** |
| `deny`, no actor | deny everybody except the patient and break-glass | same |
| `deny`, actors listed | deny those actors only | same |
| `permit`, no actor | n/a | permit everybody |
| `permit`, actors listed | n/a | permit those actors only |
| deny + permit both match | **deny wins** | **deny wins** |

`Consent` and `AuditEvent` are exempt from the filter (consent must stay manageable; auditors must see
everything). Actors are matched on `Practitioner/<id>` and `Organization/<id>` from token claims.
Not modelled: nested provisions, `provision.class/purpose/data`, security labels, delegation.

Break-the-glass requires the `clinician` role plus `X-Break-Glass: <reason>`. It bypasses consent
only (never roles, scopes or compartment) and the event is stored with `purposeOfEvent = BTG`.

## Audit and provenance

* Success events are written in the request's own transaction – if the audit insert fails, the access
  fails (fail-closed).
* Failures (403/404/422/…) are written in a second transaction so they survive the rollback.
* One `AuditEvent` per distinct patient touched, so each patient's access report is complete; a
  patient can search `AuditEvent` and only sees events whose entity is themselves.
* Every create/update/delete also produces a `Provenance` (agent = practitioner / patient / token
  subject; activity `CREATE|UPDATE|DELETE`).

## De-identification

Rules (see `deid/anonymize.py`): drop names, telecoms, photos, contacts, extensions, narrative;
replace identifiers (HMAC, or remove in anonymise mode); truncate addresses to state/country/3-digit
postal prefix; birth date to year (≥ 90 years old are capped); dates either shifted by a per-patient
offset that preserves intervals (pseudonymise) or reduced to the year (anonymise); strip attachments;
scrub free text of known patient values, e-mails, URLs, phone numbers, long numbers and dates;
rewrite every reference consistently; mark the result with `meta.security` (`PSEUDED`/`ANONYED`).
The `LLMGateway` re-checks the final text against the source patient's identifiers.

## IPS

`ips.build_ips` selects section content (excluding `entered-in-error`, refuted, inactive meds),
builds narratives, then walks references to produce a *closed* document (every reference resolves
inside the Bundle). Required sections are always present, with `emptyReason` when empty.

## Things deliberately left out

Bulk `$export`, Subscriptions, SMART authorisation-code flow (use an OIDC provider), XML, composite
search, a terminology server, multi-tenancy, at-rest encryption (use the database/volume), rate
limiting. They are listed in the README so reviewers know they are conscious cuts, not oversights.
