#!/usr/bin/env bash
# Safe release of ONE app: new revision with 0% traffic -> smoke test -> shift 100% -> or roll back.
#   ./infra/scripts/rollout.sh appointment-service appointment <tag>
set -euo pipefail
source "$(dirname "$0")/config.sh"
APP=$1; IMAGE=$2; TAG=${3:-$IMAGE_TAG}; ACR=$(out acrLoginServer)
OLD=$(az containerapp revision list -g "$RG" -n "$APP" --query "[?properties.trafficWeight>\`0\`].name | [0]" -o tsv)
SUFFIX="r${TAG:0:8}"
az containerapp update -g "$RG" -n "$APP" --image "$ACR/$IMAGE:$TAG" --revision-suffix "$SUFFIX" -o none
NEW="$APP--$SUFFIX"
az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$OLD=100" "$NEW=0" -o none
# smoke test from inside the environment (internal ingress): exec into the new revision
if az containerapp exec -g "$RG" -n "$APP" --revision "$NEW" --command "python -c \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=5)\"" >/dev/null 2>&1; then
  az containerapp ingress traffic set -g "$RG" -n "$APP" --revision-weight "$NEW=100" -o none
  az containerapp revision deactivate -g "$RG" -n "$APP" --revision "$OLD" -o none || true
  echo "rolled out $NEW"
else
  az containerapp revision deactivate -g "$RG" -n "$APP" --revision "$NEW" -o none
  echo "smoke test failed; kept $OLD" >&2; exit 1
fi
