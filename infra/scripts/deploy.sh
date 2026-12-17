#!/usr/bin/env bash
# End-to-end deployment into a NEW or existing resource group (acceptance test T10).
#   az login && ./infra/scripts/deploy.sh
set -euo pipefail
source "$(dirname "$0")/config.sh"

echo "==> 1/7 resource group $RG ($LOC)"
az group show -n "$RG" -o none 2>/dev/null || az group create -n "$RG" -l "$LOC" -o none

echo "==> 2/7 foundation (Bicep)"
PG_PASSWORD="$(openssl rand -base64 24 | tr -d '/+=' | cut -c1-24)Aa1!"
az deployment group create -g "$RG" -n foundation -f "$ROOT/infra/bicep/main.bicep" \
  -p prefix="$PREFIX" openAiLocation="${AOAI_LOC:-eastus2}" pgAdminPassword="$PG_PASSWORD" -o none

KV=$(out keyVaultName); PGHOST=$(out postgresHost); ACR=$(out acrName)
ME=$(az ad signed-in-user show --query id -o tsv)
az role assignment create --assignee-object-id "$ME" --assignee-principal-type User --role "Key Vault Secrets Officer" \
  --scope "$(az keyvault show -n "$KV" --query id -o tsv)" -o none 2>/dev/null || true
sleep 20  # RBAC propagation

echo "==> 3/7 secrets -> Key Vault (never in Git, images or logs)"
az keyvault secret set --vault-name "$KV" -n appinsights-cs --value "$(out appInsightsConnectionString)" -o none
az keyvault secret set --vault-name "$KV" -n jwt-secret --value "$(openssl rand -hex 32)" -o none
az keyvault secret set --vault-name "$KV" -n patient-ref-hmac-key --value "$(openssl rand -hex 32)" -o none
az keyvault secret set --vault-name "$KV" -n pg-admin-password --value "$PG_PASSWORD" -o none
for db in $SERVICES orchestrator; do
  az keyvault secret set --vault-name "$KV" -n "${db//_/-}-db-url" -o none \
    --value "postgresql+psycopg://pgadmin:${PG_PASSWORD}@${PGHOST}:5432/${db}?sslmode=require"
done
unset PG_PASSWORD

echo "==> 4/7 images (tag $IMAGE_TAG)"
"$ROOT/infra/scripts/build-images.sh"

echo "==> 5/7 database migrations (Container Apps jobs)"
"$ROOT/infra/scripts/migrate.sh"

echo "==> 6/7 container apps"
"$ROOT/infra/scripts/deploy-apps.sh"

echo "==> 7/7 API Management + monitoring"
"$ROOT/infra/scripts/apim.sh"
"$ROOT/infra/monitoring/deploy-monitoring.sh"
echo "Done. Next: seed data (python data/generate_synthetic.py --target azure) and RAG index (python -m agents.rag.ingest)."
