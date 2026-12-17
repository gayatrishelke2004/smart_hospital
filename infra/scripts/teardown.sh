#!/usr/bin/env bash
# Phase 18 step 4: delete cloud resources after the demo to control cost.
set -euo pipefail
source "$(dirname "$0")/config.sh"
read -r -p "Delete resource group $RG and everything in it? Type the name to confirm: " ans
[ "$ans" = "$RG" ] || { echo "aborted"; exit 1; }
az group delete -n "$RG" --yes --no-wait
echo "deletion started"
