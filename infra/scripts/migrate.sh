#!/usr/bin/env bash
# Run 'alembic upgrade head' for every service as a one-off Container Apps job (controlled pipeline step).
set -euo pipefail
source "$(dirname "$0")/config.sh"
ACR=$(out acrLoginServer); ENV=$(out environmentName); KVURI=$(out keyVaultUri)
for s in $SERVICES; do
  app="${s//_/-}-service"; job="migrate-${s//_/-}"
  ID=$(az identity show -g "$RG" -n "id-$app" --query id -o tsv)
  az containerapp job create -g "$RG" -n "$job" --environment "$ENV" --trigger-type Manual \
    --replica-timeout 600 --replica-retry-limit 1 --parallelism 1 --replica-completion-count 1 \
    --image "$ACR/$s:$IMAGE_TAG" --registry-server "$ACR" --registry-identity "$ID" \
    --mi-user-assigned "$ID" \
    --secrets "database-url=keyvaultref:${KVURI}secrets/${s//_/-}-db-url,identityref:$ID" \
    --env-vars "DATABASE_URL=secretref:database-url" \
    --command "alembic" --args "upgrade" "head" -o none 2>/dev/null || \
  az containerapp job update -g "$RG" -n "$job" --image "$ACR/$s:$IMAGE_TAG" -o none
  az containerapp job start -g "$RG" -n "$job" -o none
  echo "migration started: $job"
done
