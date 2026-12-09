#!/bin/sh
set -e
# Apply schema migrations, optionally load synthetic demo data, then start the server.
alembic upgrade head
if [ "${EHR_SEED_PATIENTS:-0}" -gt 0 ]; then
  fhir-ehr seed --patients "${EHR_SEED_PATIENTS}"
fi
exec "$@"
