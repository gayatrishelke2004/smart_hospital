# Runs local drills 1, 4 and 5 and records every time in tests\drill\drill-times.log.
# Run from the repo root with the stack (and observability add-on) already up:
#     powershell -ExecutionPolicy Bypass -File tests\drill\run-local-drills.ps1
# It pauses only where a TERMINAL screenshot is needed. Browser screenshots
# (Kibana / Prometheus / Grafana) can be taken while it waits.
$ErrorActionPreference = "Continue"
$gw  = "http://localhost:8080"
$log = "tests\drill\drill-times.log"

function Mark([string]$label) {
    $line = "{0} IST  {1} UTC  {2}" -f (Get-Date -Format "HH:mm:ss"), ((Get-Date).ToUniversalTime().ToString("HH:mm:ss")), $label
    Write-Host ""
    Write-Host ">>> $line" -ForegroundColor Cyan
    Add-Content -Path $log -Value $line
}
function Shot([string]$name) {
    Write-Host ""
    Read-Host "    Take screenshot $name of this window now, then press Enter" | Out-Null
}

Add-Content -Path $log -Value ("`n=== Local drill run {0} ===" -f (Get-Date -Format "yyyy-MM-dd"))

# ---------------- Drill 1: stop the lab service ----------------
Mark "DRILL1 injected: docker compose stop lab-service"
docker compose stop lab-service
python tests\e2e\scenarios.py --gateway $gw --only s3
Mark ("DRILL1 s3 finished with exit code {0} (1 = failed as expected)" -f $LASTEXITCODE)
Shot "25-drill1-lab-stopped-s3-fails.png"

Mark "DRILL1 diagnosed: s3 failure + lab-service missing from logs/traces"
docker compose start lab-service
Write-Host "    waiting 20 s for lab-service to catch up on queued events..."
Start-Sleep 20
Mark "DRILL1 lab-service restarted"
python tests\e2e\scenarios.py --gateway $gw --only s3
Mark ("DRILL1 recovered: s3 exit code {0} (0 = PASS)" -f $LASTEXITCODE)
Shot "27-drill1-lab-restarted-s3-passes.png"

# ---------------- Drill 4: forged tokens ----------------
Mark "DRILL4 injected: 2 x 20 forged/expired tokens"
python tests\drill\04-forged-tokens.py --gateway $gw
python tests\drill\04-forged-tokens.py --gateway $gw
Mark "DRILL4 requests finished"
Shot "28-drill4-forged-tokens-401.png"

# ---------------- Drill 5: malformed events ----------------
Mark "DRILL5 injected: malformed messages on lab-events"
docker compose exec redis redis-cli XADD lab-events "*" body "not json"
docker compose exec redis redis-cli XADD lab-events "*" body "{}"
Mark "DRILL5 messages sent"
Shot "31-drill5-malformed-event-sent.png"

Mark "DRILLS finished. Tell Claude 'drills done'."
