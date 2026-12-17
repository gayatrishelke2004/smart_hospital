#!/usr/bin/env bash
# Drill 1: stop the Lab Service. Expected: lab events queue up (backlog / dead-letter alerts),
# lab turnaround rises, EMR->lab calls fail. Recovery: start it, backlog drains, no lost events.
#   ./01-stop-lab-service.sh inject | recover
set -euo pipefail; source "$(dirname "$0")/common.sh"
case "${1:-inject}" in
  inject)
    note "drill1 inject: stopping lab-service ($MODE)"
    if [ "$MODE" = compose ]; then docker compose stop lab-service
    else REV=$(az containerapp revision list -g "$RG" -n lab-service --query "[?properties.active].name | [0]" -o tsv)
         echo "$REV" > /tmp/drill1-rev; az containerapp revision deactivate -g "$RG" -n lab-service --revision "$REV" -o none; fi
    note "now create lab orders (python tests/e2e/scenarios.py --only s3) and watch SH 4 + alerts" ;;
  recover)
    if [ "$MODE" = compose ]; then docker compose start lab-service
    else az containerapp revision activate -g "$RG" -n lab-service --revision "$(cat /tmp/drill1-rev)" -o none; fi
    note "drill1 recover: lab-service started; confirm backlog drains (SH 4) and orders appear in GET /lab/v1/lab/orders" ;;
esac
