#!/usr/bin/env bash
# API Management in front of the gateway backend: JWT validation, rate limits, size limits,
# correlation id. One APIM API per service path prefix (identity, patient, appointment, ...).
set -euo pipefail
source "$(dirname "$0")/config.sh"
APIM=$(out apimName); KV=$(out keyVaultName)
GW="https://$(az deployment group show -g "$RG" -n apps --query properties.outputs.gatewayFqdn.value -o tsv)"
JWT_B64=$(az keyvault secret show --vault-name "$KV" -n jwt-secret --query value -o tsv | tr -d '\n' | base64 -w0)
az apim nv create -g "$RG" --service-name "$APIM" --named-value-id jwt-signing-key --display-name jwt-signing-key \
  --value "$JWT_B64" --secret true -o none 2>/dev/null || \
az apim nv update -g "$RG" --service-name "$APIM" --named-value-id jwt-signing-key --value "$JWT_B64" -o none
for api in identity patient doctor appointment emr lab pharmacy billing beds notification chat; do
  az apim api create -g "$RG" --service-name "$APIM" --api-id "$api" --display-name "$api" --path "$api" \
    --service-url "$GW/$api" --protocols https --subscription-required false -o none 2>/dev/null || true
  for m in GET POST PUT DELETE; do
    az apim api operation create -g "$RG" --service-name "$APIM" --api-id "$api" --operation-id "${m,,}-all" \
      --display-name "$m /*" --method "$m" --url-template "/*" -o none 2>/dev/null || true
  done
  POLICY="$ROOT/infra/apim/api-policy.xml"; [ "$api" = "identity" ] && POLICY="$ROOT/infra/apim/identity-policy.xml"
  az rest --method put -o none \
    --uri "https://management.azure.com$(az apim show -g "$RG" -n "$APIM" --query id -o tsv)/apis/$api/policies/policy?api-version=2022-08-01" \
    --body "$(python3 -c "import json,sys; print(json.dumps({'properties':{'format':'rawxml','value':open(sys.argv[1]).read()}}))" "$POLICY")"
done
echo "API Management gateway: $(az apim show -g "$RG" -n "$APIM" --query gatewayUrl -o tsv)"
