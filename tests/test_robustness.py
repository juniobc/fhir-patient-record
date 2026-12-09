from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from tests.conftest import patient_doc


def test_unexpected_error_is_500_without_leaking_details(app, api, make, monkeypatch):
    p = make(patient_doc())

    def boom(*_a, **_k):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("fhir_ehr.fhir.store.Store.read", boom)
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get(f"/Patient/{p['id']}", headers=api.system())
    assert r.status_code == 500
    assert r.json()["issue"][0]["code"] == "exception"
    assert "secret" not in r.text


def test_framework_errors_are_operation_outcomes(api):
    assert api.client.get("/Patient/1/_history/abc", headers=api.system()).status_code == 400
    r = api.client.request("TRACE", "/Patient/1", headers=api.system())
    assert r.status_code == 405 and r.json()["resourceType"] == "OperationOutcome"


def test_concurrent_updates_with_if_match_exactly_one_wins(app, settings, make, api):
    if settings.database_url.startswith("sqlite"):
        # in-memory SQLite shares one connection; real concurrency is covered on PostgreSQL in CI
        return
    p = make(patient_doc())
    results: list[int] = []

    def worker(n: int) -> None:
        r = api.client.put(
            f"/Patient/{p['id']}",
            json={**p, "gender": ["male", "other"][n % 2], "active": bool(n % 2)},
            headers={**api.system(), "If-Match": 'W/"1"'},
        )
        results.append(r.status_code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 412]


def test_history_since_and_system_history(api, make):
    p = make(patient_doc())
    h = api.system()
    assert (
        api.client.get(f"/Patient/{p['id']}/_history?_since=2999-01-01", headers=h).json()["total"]
        == 0
    )
    sys_hist = api.client.get("/_history?_count=5", headers=h).json()
    assert sys_hist["total"] >= 2 and len(sys_hist["entry"]) <= 5
    assert api.client.get("/Patient/_history", headers=h).json()["total"] == 1
    assert api.client.get("/_history", headers=api.clinician()).status_code == 403
