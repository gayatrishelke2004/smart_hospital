# shared helpers for drills. MODE=azure (default) or MODE=compose
MODE="${MODE:-azure}"
source "$(dirname "$0")/../../infra/scripts/config.sh" 2>/dev/null || true
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }
note() { echo "[$(stamp)] $*" | tee -a "$(dirname "$0")/drill-log.txt"; }
