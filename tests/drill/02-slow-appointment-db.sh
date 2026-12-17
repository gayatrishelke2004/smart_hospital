#!/usr/bin/env bash
# Drill 2: make the Appointment database slow by holding a lock on the appointments table.
# Expected: booking p95 alert, database pressure; traces show slow db.query spans.
#   ./02-slow-appointment-db.sh inject [seconds]   (lock is released automatically)
set -euo pipefail; source "$(dirname "$0")/common.sh"
SECS="${2:-600}"
SQL="BEGIN; LOCK TABLE appointments IN SHARE ROW EXCLUSIVE MODE; SELECT pg_sleep($SECS); COMMIT;"
note "drill2 inject: locking appointments for ${SECS}s ($MODE)"
if [ "$MODE" = compose ]; then
  docker compose exec -T postgres psql -U postgres -d appointment -c "$SQL"
else
  KV=$(out keyVaultName); HOST=$(out postgresHost)
  PGPASSWORD=$(az keyvault secret show --vault-name "$KV" -n pg-admin-password --query value -o tsv) \
    psql "host=$HOST dbname=appointment user=pgadmin sslmode=require" -c "$SQL"
fi
note "drill2 lock released; compare SH 2 before/after"
