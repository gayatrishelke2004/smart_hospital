#!/usr/bin/env bash
# Drill 3: wrong Azure OpenAI deployment name for the Concierge Agent.
# Expected: agent failures + sh.llm.errors, exception spike; chat falls back to a friendly message / rule path.
#   ./03-wrong-aoai-deployment.sh inject | recover
set -euo pipefail; source "$(dirname "$0")/common.sh"
case "${1:-inject}" in
  inject)  az containerapp update -g "$RG" -n agent-concierge --set-env-vars CHAT_DEPLOYMENT=does-not-exist -o none
           note "drill3 inject: CHAT_DEPLOYMENT=does-not-exist on agent-concierge; send chats and watch SH 5" ;;
  recover) az containerapp update -g "$RG" -n agent-concierge --set-env-vars CHAT_DEPLOYMENT="${CHAT_DEPLOYMENT:-gpt-4.1-mini}" -o none
           note "drill3 recover: new revision with correct deployment" ;;
esac
