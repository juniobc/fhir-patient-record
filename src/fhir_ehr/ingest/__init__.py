"""Document ingestion: any supported source format, any language, to a FHIR draft Bundle.

Nothing here writes to the database. The result is a *transaction Bundle* the caller reviews and
then submits with ``POST /`` (so validation, authorisation, Consent and audit all apply).
"""

from fhir_ehr.ingest.pipeline import IngestError, IngestResult, ingest

__all__ = ["IngestError", "IngestResult", "ingest"]
