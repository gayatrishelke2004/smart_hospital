#!/usr/bin/env bash
# Build and push all images with ACR Tasks, tagged with the Git commit id.
set -euo pipefail
source "$(dirname "$0")/config.sh"
ACR=$(out acrName)
cd "$ROOT"
for s in $SERVICES; do
  az acr build -r "$ACR" -t "$s:$IMAGE_TAG" -f "services/$s/Dockerfile" . --no-logs -o none &
done
az acr build -r "$ACR" -t "agents:$IMAGE_TAG" -f agents/Dockerfile . --no-logs -o none &
az acr build -r "$ACR" -t "gateway:$IMAGE_TAG" -f gateway/Dockerfile . --no-logs -o none &
wait
echo "images pushed: $IMAGE_TAG"
