from __future__ import annotations

import time

import jwt
import pytest
from fastapi.testclient import TestClient
from tests.conftest import Api, cond_doc, obs_doc, patient_doc

from fhir_ehr.api.app import create_app
from fhir_ehr.security.scopes import parse_scopes


def actors(api, *refs):
    for ref in refs:
        rtype, rid = ref.split("/")
        body = {
            "resourceType": rtype,
            "id": rid,
            "name": "x" if rtype == "Organization" else [{"family": "X"}],
        }
        assert api.client.put(ref, json=body, headers=api.system()).status_code in (200, 201)


def consent(pid, ptype="deny", actors=None, status="active", period=None):
    c = {
        "resourceType": "Consent",
        "status": status,
        "scope": {
            "coding": [
                {
                    "system": "http://terminology.hl7.org/CodeSystem/consentscope",
                    "code": "patient-privacy",
                }
            ]
        },
        "category": [{"coding": [{"system": "http://loinc.org", "code": "59284-0"}]}],
        "patient": {"reference": f"Patient/{pid}"},
        "provision": {"type": ptype},
    }
    if actors:
        c["provision"]["actor"] = [
            {
                "role": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/v3-ParticipationType",
                            "code": "IRCP",
                        }
                    ]
                },
                "reference": {"reference": a},
            }
            for a in actors
        ]
    if period:
        c["provision"]["period"] = period
    return c


# ---------------------------------------------------------------------- scopes


def test_scope_parsing_v1_and_v2():
    sc = parse_scopes(
        "openid patient/Observation.read user/*.cruds system/Patient.write "
        "patient/Condition.rs bogus/X.read user/Obs.read launch/patient user/Patient.xyz"
    )
    kinds = {(s.context, s.rtype): s.perms for s in sc}
    assert kinds[("patient", "Observation")] == frozenset("rs")
    assert kinds[("user", "*")] == frozenset("cruds")
    assert kinds[("system", "Patient")] == frozenset("cud")
    assert kinds[("patient", "Condition")] == frozenset("rs")
    assert ("user", "Patient") not in kinds
    assert not any(s.context == "bogus" for s in sc)


# --------------------------------------------------------------------- tokens


def test_token_validation(api, settings):
    bad_sig = jwt.encode(
        {
            "sub": "x",
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "roles": ["system"],
            "scope": "system/*.cruds",
        },
        "wrong-secret-wrong-secret-wrong!",
        algorithm="HS256",
    )
    expired = api.token(["system"], "system/*.cruds")
    claims = jwt.decode(expired, options={"verify_signature": False})
    expired = jwt.encode(
        {**claims, "exp": int(time.time()) - 10},
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    wrong_aud = jwt.encode(
        {**claims, "aud": "someone-else"}, settings.jwt_secret.get_secret_value(), algorithm="HS256"
    )
    none_alg = jwt.encode(claims, key=None, algorithm="none")
    for tok in (bad_sig, expired, wrong_aud, none_alg, "garbage"):
        r = api.client.get("/Patient", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 401, tok
    assert api.client.get("/Patient", headers={"Authorization": "Basic abc"}).status_code == 401


def test_oidc_mode_with_injected_key(settings):
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    s = settings.model_copy(update={"auth_mode": "oidc", "oidc_issuer": "https://idp.example"})
    app = create_app(s, key_resolver=lambda _t: key.public_key(), create_tables=True)
    now = int(time.time())
    claims = {
        "sub": "u1",
        "iss": "https://idp.example",
        "aud": s.jwt_audience,
        "iat": now,
        "exp": now + 60,
        "scope": "system/*.cruds",
        "roles": ["system"],
    }
    good = jwt.encode(claims, key, algorithm="RS256")
    wrong_iss = jwt.encode({**claims, "iss": "https://evil.example"}, key, algorithm="RS256")
    with TestClient(app) as c:
        assert c.get("/Patient", headers={"Authorization": f"Bearer {good}"}).status_code == 200
        assert (
            c.get("/Patient", headers={"Authorization": f"Bearer {wrong_iss}"}).status_code == 401
        )
        # HS256 tokens signed with the builtin secret are not accepted in oidc mode
        hs = jwt.encode(claims, s.jwt_secret.get_secret_value(), algorithm="HS256")
        assert c.get("/Patient", headers={"Authorization": f"Bearer {hs}"}).status_code == 401
        assert c.post("/auth/token", data={"grant_type": "password"}).status_code == 404


def test_oidc_without_resolver_rejects():
    from fhir_ehr.config import Settings

    s = Settings(database_url="sqlite+pysqlite://", auth_mode="oidc")
    app = create_app(s, create_tables=True)
    with TestClient(app) as c:
        assert c.get("/Patient", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_auth_disabled_mode_is_open(settings):
    s = settings.model_copy(update={"auth_mode": "disabled"})
    app = create_app(s, create_tables=True)
    with TestClient(app) as c:
        assert c.get("/Patient").status_code == 200


# ------------------------------------------------------------------ demo server


def test_demo_token_endpoint(api, make):
    c = api.client
    pw = api.settings.demo_password.get_secret_value()
    r = c.post(
        "/auth/token", data={"grant_type": "password", "username": "dr.alves", "password": pw}
    )
    assert r.status_code == 200 and r.json()["token_type"] == "Bearer"
    tok = r.json()["access_token"]
    assert c.get("/Patient", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert (
        c.post(
            "/auth/token", data={"grant_type": "password", "username": "dr.alves", "password": "no"}
        ).status_code
        == 401
    )
    assert c.post("/auth/token", data={"grant_type": "implicit"}).status_code == 400
    # client credentials only for system clients
    ok = c.post(
        "/auth/token",
        data={"grant_type": "client_credentials", "client_id": "importer", "client_secret": pw},
    )
    assert ok.status_code == 200
    assert (
        c.post(
            "/auth/token",
            data={"grant_type": "client_credentials", "client_id": "dr.alves", "client_secret": pw},
        ).status_code
        == 400
    )
    # patient launch needs a real patient
    assert (
        c.post(
            "/auth/token", data={"grant_type": "password", "username": "patient", "password": pw}
        ).status_code
        == 400
    )
    assert (
        c.post(
            "/auth/token",
            data={
                "grant_type": "password",
                "username": "patient",
                "password": pw,
                "patient": "nope",
            },
        ).status_code
        == 400
    )
    p = make(patient_doc())
    r = c.post(
        "/auth/token",
        data={"grant_type": "password", "username": "patient", "password": pw, "patient": p["id"]},
    )
    assert r.json()["patient"] == p["id"] and "patient/*.rs" in r.json()["scope"]
    # a clinician cannot ask for system scopes
    r = c.post(
        "/auth/token",
        data={
            "grant_type": "password",
            "username": "dr.alves",
            "password": pw,
            "scope": "openid system/*.cruds user/Patient.rs",
        },
    )
    assert "system/" not in r.json()["scope"] and "user/Patient.rs" in r.json()["scope"]


# --------------------------------------------------------------- RBAC + scopes


def test_role_matrix_and_scopes(api, make):
    p = make(patient_doc())
    # admin has no clinical access
    assert api.client.get(f"/Patient/{p['id']}", headers=api.role("admin")).status_code == 403
    assert (
        api.client.post(
            "/Organization",
            json={"resourceType": "Organization", "name": "x"},
            headers=api.role("admin"),
        ).status_code
        == 201
    )
    # auditor reads only audit/provenance
    assert api.client.get(f"/Patient/{p['id']}", headers=api.role("auditor")).status_code == 403
    assert api.client.get("/AuditEvent", headers=api.role("auditor")).status_code == 200
    # researcher never reads raw data
    assert api.client.get("/Patient", headers=api.role("researcher")).status_code == 403
    # a read-only scope cannot write
    ro = api.headers(api.token(["clinician"], "user/*.rs", practitioner="prac-1"))
    assert api.client.get(f"/Patient/{p['id']}", headers=ro).status_code == 200
    assert api.client.post("/Patient", json=patient_doc(), headers=ro).status_code == 403
    # a scope for one type does not leak others
    only_obs = api.headers(api.token(["clinician"], "user/Observation.rs"))
    assert api.client.get(f"/Patient/{p['id']}", headers=only_obs).status_code == 403
    assert api.client.get("/Observation", headers=only_obs).status_code == 200
    assert api.client.get("/Patient", headers=only_obs).status_code == 403
    # no resource scopes at all
    none = api.headers(api.token(["clinician"], "openid"))
    assert api.client.get("/Observation", headers=none).status_code == 403
    # clinician cannot write Practitioner/Organization
    assert (
        api.client.post(
            "/Organization",
            json={"resourceType": "Organization", "name": "x"},
            headers=api.clinician(),
        ).status_code
        == 403
    )


def test_patient_sees_only_own_compartment(api, make):
    ana = make(patient_doc("Silva", "Ana"))
    bob = make(patient_doc("Smith", "Bob"))
    oa = make(obs_doc(ana["id"]))
    ob = make(obs_doc(bob["id"]))
    h = api.patient(ana["id"])
    assert api.client.get(f"/Patient/{ana['id']}", headers=h).status_code == 200
    assert api.client.get(f"/Patient/{bob['id']}", headers=h).status_code == 403
    assert api.client.get(f"/Observation/{ob['id']}", headers=h).status_code == 403
    assert api.client.get(f"/Observation/{oa['id']}", headers=h).status_code == 200
    got = api.client.get("/Observation", headers=h).json()
    assert got["total"] == 1 and got["entry"][0]["resource"]["id"] == oa["id"]
    assert api.client.get("/Patient", headers=h).json()["total"] == 1
    # includes cannot smuggle other patients' data either
    r = api.client.get("/Observation?_include=*&_revinclude=Observation:patient", headers=h).json()
    assert {e["resource"]["id"] for e in r["entry"]} <= {oa["id"], ana["id"]}
    # patient token without a patient context is useless
    nopat = api.headers(api.token(["patient"], "patient/*.rs"))
    assert api.client.get("/Observation", headers=nopat).status_code == 403
    # history of another patient's resource
    assert api.client.get(f"/Observation/{ob['id']}/_history", headers=h).status_code == 403
    assert api.client.get("/Observation/_history", headers=h).status_code == 200
    assert api.client.get("/_history", headers=h).status_code == 403


def test_patient_cannot_write_clinical_data(api, make):
    p = make(patient_doc())
    h = api.patient(p["id"])
    assert api.client.post("/Observation", json=obs_doc(p["id"]), headers=h).status_code == 403
    assert api.client.delete(f"/Patient/{p['id']}", headers=h).status_code == 403
    # even with write scopes in the token, the role matrix wins
    h2 = api.headers(api.token(["patient"], "patient/*.cruds", patient=p["id"]))
    assert api.client.post("/Observation", json=obs_doc(p["id"]), headers=h2).status_code == 403
    # but the patient may record a Consent about themselves, not about others
    assert api.client.post("/Consent", json=consent(p["id"]), headers=h2).status_code == 201
    other = make(patient_doc("Other"))
    assert api.client.post("/Consent", json=consent(other["id"]), headers=h2).status_code == 403


# ---------------------------------------------------------------------- consent


def test_deny_all_consent_blocks_staff_but_not_patient(api, make):
    p = make(patient_doc())
    o = make(obs_doc(p["id"]))
    make(consent(p["id"]))
    doc = api.clinician()
    assert api.client.get(f"/Observation/{o['id']}", headers=doc).status_code == 403
    assert api.client.get(f"/Patient/{p['id']}", headers=doc).status_code == 403
    assert api.client.get("/Observation", headers=doc).json()["total"] == 0
    assert api.client.get(f"/Patient/{p['id']}/$everything", headers=doc).status_code == 403
    assert api.client.post("/Observation", json=obs_doc(p["id"]), headers=doc).status_code == 403
    mine = api.patient(p["id"])
    assert api.client.get(f"/Observation/{o['id']}", headers=mine).status_code == 200
    # the Consent resource itself stays visible to staff, so it can be managed
    assert api.client.get(f"/Consent?patient={p['id']}", headers=doc).json()["total"] == 1


def test_actor_specific_deny_and_inactive_or_expired_consents(api, make):
    p = make(patient_doc())
    o = make(obs_doc(p["id"]))
    actors(api, "Practitioner/prac-9", "Organization/org-bad")
    deny_other = make(consent(p["id"], actors=["Practitioner/prac-9"]))
    doc = api.clinician("prac-1")
    assert api.client.get(f"/Observation/{o['id']}", headers=doc).status_code == 200
    blocked = api.clinician("prac-9")
    assert api.client.get(f"/Observation/{o['id']}", headers=blocked).status_code == 403
    # org-level deny
    make(consent(p["id"], actors=["Organization/org-bad"]))
    assert (
        api.client.get(
            f"/Observation/{o['id']}", headers=api.clinician("prac-1", "org-bad")
        ).status_code
        == 403
    )
    # revoking (status inactive) lifts the restriction
    api.client.put(
        f"/Consent/{deny_other['id']}",
        json={**deny_other, "status": "inactive"},
        headers=api.system(),
    )
    assert api.client.get(f"/Observation/{o['id']}", headers=blocked).status_code == 200
    # expired period => not in force
    p2 = make(patient_doc("Two"))
    o2 = make(obs_doc(p2["id"]))
    make(consent(p2["id"], period={"start": "2000-01-01", "end": "2001-01-01"}))
    assert api.client.get(f"/Observation/{o2['id']}", headers=doc).status_code == 200
    make(consent(p2["id"], period={"start": "2999-01-01"}))
    assert api.client.get(f"/Observation/{o2['id']}", headers=doc).status_code == 200


def test_opt_in_policy(settings):
    s = settings.model_copy(update={"consent_policy": "opt-in"})
    app = create_app(s, create_tables=True)
    with TestClient(app) as c:
        api = Api(app, s)
        sysh = api.system()
        p = c.post("/Patient", json=patient_doc(), headers=sysh).json()
        # nothing may be written for a patient who has not opted in ...
        assert c.post("/Observation", json=obs_doc(p["id"]), headers=sysh).status_code == 403
        # ... so first record a permit for everybody, write the data, then narrow it
        open_all = c.post("/Consent", json=consent(p["id"], "permit"), headers=sysh).json()
        o = c.post("/Observation", json=obs_doc(p["id"]), headers=sysh).json()
        c.put(f"/Consent/{open_all['id']}", json={**open_all, "status": "inactive"}, headers=sysh)
        doc = api.clinician("prac-1")
        assert c.get(f"/Observation/{o['id']}", headers=doc).status_code == 403
        assert c.get("/Observation", headers=doc).json()["total"] == 0
        for pid in ("prac-1", "prac-2"):
            c.put(
                f"/Practitioner/{pid}",
                json={"resourceType": "Practitioner", "id": pid, "name": [{"family": "X"}]},
                headers=sysh,
            )
        c.post("/Consent", json=consent(p["id"], "permit", ["Practitioner/prac-1"]), headers=sysh)
        assert c.get(f"/Observation/{o['id']}", headers=doc).status_code == 200
        assert c.get("/Observation", headers=doc).json()["total"] == 1
        assert c.get(f"/Observation/{o['id']}", headers=api.clinician("prac-2")).status_code == 403
        # explicit deny beats permit
        c.post("/Consent", json=consent(p["id"], "deny", ["Practitioner/prac-1"]), headers=sysh)
        assert c.get(f"/Observation/{o['id']}", headers=doc).status_code == 403


def test_break_glass_overrides_consent_and_is_audited(api, make):
    p = make(patient_doc())
    o = make(obs_doc(p["id"]))
    make(consent(p["id"]))
    doc = api.clinician()
    r = api.client.get(
        f"/Observation/{o['id']}", headers={**doc, "X-Break-Glass": "unconscious patient in ER"}
    )
    assert r.status_code == 200
    # a non-clinician cannot break the glass
    nurse = api.headers(api.token(["patient"], "patient/*.rs", patient="someone-else"))
    assert (
        api.client.get(
            f"/Observation/{o['id']}", headers={**nurse, "X-Break-Glass": "x"}
        ).status_code
        == 403
    )
    events = api.client.get("/AuditEvent?purpose=BTG", headers=api.role("auditor")).json()
    assert events["total"] == 1
    ev = events["entry"][0]["resource"]
    assert ev["purposeOfEvent"][0]["text"] == "unconscious patient in ER"
    assert any(e["what"]["reference"] == f"Patient/{p['id']}" for e in ev["entity"])


# -------------------------------------------------------------------------- audit


def test_audit_trail_records_success_denial_and_failure(api, make):
    p = make(patient_doc())
    doc = api.clinician("prac-7")
    api.client.get(f"/Patient/{p['id']}", headers=doc)
    api.client.get("/Patient/missing", headers=doc)  # 404 audited
    api.client.get(f"/Patient/{p['id']}", headers=api.role("admin"))  # 403 audited
    api.client.get("/Patient?family=silva", headers=doc)
    ev = api.client.get("/AuditEvent?_count=100", headers=api.role("auditor")).json()["entry"]
    evs = [e["resource"] for e in ev]
    reads = [
        e
        for e in evs
        if e["subtype"][0]["code"] == "read"
        and e["outcome"] == "0"
        and e["agent"][0]["who"].get("reference") == "Practitioner/prac-7"
    ]
    assert reads and any(
        en["what"]["reference"] == f"Patient/{p['id']}" for en in reads[0]["entity"]
    )
    assert any(e["outcome"] == "4" and "404" in e.get("outcomeDesc", "") for e in evs)
    assert any(e["outcome"] == "4" and "403" in e.get("outcomeDesc", "") for e in evs)
    searches = [e for e in evs if e["subtype"][0]["code"] == "search-type"]
    assert searches and any("query" in en for s in searches for en in s.get("entity", []))
    creates = [e for e in evs if e["subtype"][0]["code"] == "create"]
    assert creates  # writes by the system user are audited too
    # AuditEvents cannot be altered or deleted through the API
    some = evs[0]
    assert (
        api.client.put(f"/AuditEvent/{some['id']}", json=some, headers=api.system()).status_code
        == 405
    )
    assert api.client.delete(f"/AuditEvent/{some['id']}", headers=api.system()).status_code == 405


def test_patient_can_read_own_access_report_only(api, make):
    ana = make(patient_doc("Silva"))
    bob = make(patient_doc("Smith"))
    api.client.get(f"/Patient/{ana['id']}", headers=api.clinician("prac-1"))
    api.client.get(f"/Patient/{bob['id']}", headers=api.clinician("prac-2"))
    r = api.client.get("/AuditEvent?_count=100", headers=api.patient(ana["id"])).json()
    assert r["total"] >= 1
    for e in r["entry"]:
        refs = [en["what"]["reference"] for en in e["resource"].get("entity", [])]
        assert f"Patient/{ana['id']}" in refs and f"Patient/{bob['id']}" not in refs


def test_provenance_written_for_every_change(api, make):
    p = make(patient_doc())
    api.client.put(
        f"/Patient/{p['id']}", json={**p, "gender": "other"}, headers=api.clinician("prac-3")
    )
    prov = api.client.get(
        f"/Provenance?target=Patient/{p['id']}", headers=api.role("auditor")
    ).json()
    assert prov["total"] == 2
    activities = sorted(e["resource"]["activity"]["coding"][0]["code"] for e in prov["entry"])
    assert activities == ["CREATE", "UPDATE"]
    api.client.delete("/Observation/none", headers=api.system())
    o = make(obs_doc(p["id"]))
    api.client.delete(f"/Observation/{o['id']}", headers=api.system())
    prov = api.client.get(
        f"/Provenance?target=Observation/{o['id']}", headers=api.role("auditor")
    ).json()
    assert prov["total"] == 2


def test_security_headers_present(api):
    r = api.client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "path", ["/Patient", "/Observation/1", "/Patient/1/$everything", "/_history"]
)
def test_every_phi_route_requires_auth(api, path):
    assert api.client.get(path).status_code == 401
    _ = cond_doc
