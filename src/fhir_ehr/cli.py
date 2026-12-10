"""Command line: ``fhir-ehr seed | openapi | demo | convert``."""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import func, select

from fhir_ehr.api.app import create_app
from fhir_ehr.config import get_settings
from fhir_ehr.db import ResourceRow, create_schema
from fhir_ehr.fhir.bundle import process_bundle
from fhir_ehr.fhir.store import Store
from fhir_ehr.security.policy import AccessPolicy
from fhir_ehr.security.principal import Principal
from fhir_ehr.security.scopes import parse_scopes
from fhir_ehr.service import Ctx, FhirService
from fhir_ehr.synthetic.generator import generate, reference_bundle


def seed(patients: int, seed_value: int, *, force: bool = False) -> int:
    """Load synthetic data in-process (through the same validation/authorisation path)."""
    settings = get_settings()
    app = create_app(settings)
    create_schema(app.state.engine)
    principal = Principal("seed-script", frozenset({"system"}), parse_scopes("system/*.cruds"))
    done = 0
    with app.state.session_factory() as session:
        if not force and session.scalar(
            select(func.count())
            .select_from(ResourceRow)
            .where(ResourceRow.resource_type == "Patient")
        ):
            return 0
        store = Store(session, settings)
        svc = FhirService(
            Ctx(session, settings, principal, store, AccessPolicy(session, settings, principal))
        )
        process_bundle(svc, reference_bundle())
        session.commit()
        for bundle in generate(patients, seed_value):
            process_bundle(svc, bundle)
            session.commit()
            done += 1
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fhir-ehr")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("seed", help="load synthetic patients into the configured database")
    sp.add_argument("--patients", type=int, default=25)
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--force", action="store_true", help="load even if patients already exist")
    sub.add_parser("openapi", help="print the OpenAPI document")
    dp = sub.add_parser("demo", help="start the server and open the assistant with a guided tour")
    dp.add_argument("--port", type=int, default=8000)
    dp.add_argument("--patients", type=int, default=12)
    dp.add_argument("--browser", action="store_true", help="open the web browser, not a window")
    dp.add_argument("--no-tour", action="store_true", help="do not start the guided tour")
    dp.add_argument("--speed", type=float, default=1.0, help="tour speed multiplier")
    cp = sub.add_parser(
        "convert",
        help="convert documents (FHIR, CDA, HL7 v2, PDF, Word, RTF, HTML, e-mail, scans, text) "
        "into a FHIR R4 transaction Bundle, without a server",
    )
    cp.add_argument("files", nargs="+", help="files or directories")
    cp.add_argument("-o", "--out", help="output file (one input) or directory (several)")
    cp.add_argument(
        "--allow-remote-model",
        action="store_true",
        help="allow a hosted model (the document is identifiable)",
    )
    cp.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.cmd == "convert":
        from fhir_ehr.convert import run as convert

        return convert(args.files, args.out, args.allow_remote_model, args.quiet)
    if args.cmd == "demo":
        from fhir_ehr.demo import run

        return run(
            port=args.port,
            patients=args.patients,
            window=not args.browser,
            tour=not args.no_tour,
            speed=args.speed,
        )
    if args.cmd == "seed":
        n = seed(args.patients, args.seed, force=args.force)
        if n:
            print(f"Loaded {n} synthetic patients (+ reference organisations/practitioners).")
        else:
            print("Database already has patients; nothing loaded (use --force to add more).")
        return 0
    json.dump(create_app().openapi(), sys.stdout, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
