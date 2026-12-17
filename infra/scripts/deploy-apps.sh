#!/usr/bin/env bash
# Deploy/refresh all Container Apps from apps.bicep (new revision per image tag).
set -euo pipefail
source "$(dirname "$0")/config.sh"
IDS=$(az deployment group show -g "$RG" -n foundation --query properties.outputs.identityIds.value -o json)
APIM_IPS=$(az apim show -g "$RG" -n "$(out apimName)" --query "publicIpAddresses" -o json 2>/dev/null || echo '[]')
[ "$APIM_IPS" = "null" ] && APIM_IPS='[]'
APIM_CIDRS=$(echo "$APIM_IPS" | python3 -c "import json,sys; print(json.dumps([i+'/32' for i in json.load(sys.stdin) or []]))")
az deployment group create -g "$RG" -n apps -f "$ROOT/infra/bicep/apps.bicep" -o none -p \
  environmentId="$(out environmentId)" acrLoginServer="$(out acrLoginServer)" imageTag="$IMAGE_TAG" \
  keyVaultUri="$(out keyVaultUri)" serviceBusNamespace="$(out serviceBusNamespace)" identityIds="$IDS" \
  openAiEndpoint="$(out openAiEndpoint)" searchEndpoint="$(out searchEndpoint)" storageAccount="$(out storageAccount)" \
  logAnalyticsWorkspaceId="$(out logAnalyticsWorkspaceId)" apimOutboundIps="$APIM_CIDRS"
echo "gateway backend: https://$(az deployment group show -g "$RG" -n apps --query properties.outputs.gatewayFqdn.value -o tsv)"
