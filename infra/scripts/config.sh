#!/usr/bin/env bash
# Shared settings for the deployment scripts. Override with environment variables.
export RG="${RG:-rg-smarthospital-dev}"
export LOC="${LOC:-centralindia}"
export PREFIX="${PREFIX:-smarthosp}"
export IMAGE_TAG="${IMAGE_TAG:-$(git rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M)}"
export SERVICES="identity patient doctor_staff appointment emr lab pharmacy billing bed_ward notification"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"; export ROOT
out() { az deployment group show -g "$RG" -n foundation --query "properties.outputs.$1.value" -o tsv; }
