# /agent_hermes/local-deploy/status.ps1
#
# Reports whether the Hermes agent started by start.ps1 is running (by PID
# file + process check), prints the resolved plant/Ollama targets, and lists
# the current run's log files (plus how many older run-*/ folders exist
# under local-deploy/logs/). Does not start, stop or delete anything.
#
# Honors the same AGENT_BASE_URL / OLLAMA_HOST overrides as start.ps1.

$LocalDeployDir = $PSScriptRoot
$LogsDir = Join-Path $LocalDeployDir "logs"
$AgentBaseUrl = if ($env:AGENT_BASE_URL) { $env:AGENT_BASE_URL } else { "http://127.0.0.1:6060" }
$OllamaHost = if ($env:OLLAMA_HOST) { $env:OLLAMA_HOST } else { "http://127.0.0.1:11434" }

function Write-Step($msg) { Write-Host "[HERMES] $msg" }

$AgentPidFile = Join-Path $LocalDeployDir "agent.pid"
$running = $false
$targetPid = $null
if (Test-Path $AgentPidFile) {
    $targetPid = Get-Content $AgentPidFile -ErrorAction SilentlyContinue
    if ($targetPid -and (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {
        $running = $true
    }
}
$processState = if ($running) { "running (PID $targetPid)" } else { "not running" }
Write-Host "[HERMES] Hermes agent: $processState"

function Test-Reachable($url) {
    try {
        Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 | Out-Null
        return $true
    } catch {
        return $false
    }
}

$plantState = if (Test-Reachable "$AgentBaseUrl/health") { "reachable" } else { "not reachable" }
$ollamaState = if (Test-Reachable "$OllamaHost/api/tags") { "reachable" } else { "not reachable" }
Write-Host "[HERMES] Plant ($AgentBaseUrl): $plantState"
Write-Host "[HERMES] Ollama ($OllamaHost): $ollamaState"
Write-Host ""

# --- Current run's logs -------------------------------------------------------
$CurrentRunFile = Join-Path $LogsDir ".current-run"
$CurrentRunDir = $null
if (Test-Path $CurrentRunFile) {
    $currentRunName = (Get-Content $CurrentRunFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($currentRunName) {
        $candidate = Join-Path $LogsDir $currentRunName
        if (Test-Path $candidate) { $CurrentRunDir = $candidate }
    }
}
if (-not $CurrentRunDir -and (Test-Path $LogsDir)) {
    $CurrentRunDir = Get-ChildItem $LogsDir -Directory -Filter "run-*" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}

if ($CurrentRunDir) {
    Write-Step "Current run's logs: $CurrentRunDir"
    Get-ChildItem $CurrentRunDir -Filter "*.log" -ErrorAction SilentlyContinue | ForEach-Object {
        Write-Host "[HERMES]   $($_.FullName)  ($([math]::Round($_.Length / 1KB, 1)) KB, last write $($_.LastWriteTime))"
    }
} else {
    Write-Step "No run logs found yet under $LogsDir (nothing started with start.ps1 here yet)."
}

if (Test-Path $LogsDir) {
    $allRuns = Get-ChildItem $LogsDir -Directory -Filter "run-*" -ErrorAction SilentlyContinue
    $olderCount = [Math]::Max(0, $allRuns.Count - 1)
    if ($olderCount -gt 0) {
        Write-Step "$olderCount older run-*/ folder(s) also under $LogsDir -- delete or archive freely."
    }
}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=42369d4a585461bc19a3f18921ee2d480c622cb9fb18dd6465b995af134a4fb986810ee55a4f5dead43b78831d38b97316a24b69a5429a5ed61c354a6950434f sig=qxPll85hnCbRlCoOrwXACvcbJx9vDBdy6KVB8ZimjUhhYAUfyW/dJpYL34fx9/UuwMMJ88qbkE3GJv7i2ta7WAFBEY0A43Ma8U/WfObb1VAQaIcL8BrhwXZ7YjoRT/OlnGEFF0HE2chX3UnIMDa6DPHgKXIoOTG0niEsnH7IOWf2wcRoJ5+aa5m8a+I7SvDBlWhnZhpVKB7ACipJE/WSzQnnRuX73rmXMztC+nap4nWpq2DyO2lE0ZlMV+VCmi3s1JJrh/qb3t1PGOgzC/aBQTAKGmfW+s7xiLb89tH0Dpi4x8Kt0eLpz7MsK6dsjaHYO+x0tHl2LLBdu79R7G8eqPVoRLo4+eq8LZGj1pshGWykmbzzP0IXYRXmY0Tr1IRWsbgvJO9xgxokHVKCPRQ+XynpHScF3gV+a2VEEKQGtKyAEpWXgQcJ+/IyAudFFLCEJ2OC/haUeRP7aANS2arMC/6yCP9V1RpeSKAv1BB5xisZcnrZfStA2Q8qRBl8aui3SQ11NCdgFHNweQ9OgDLYkGlTNJ7ox/ttP9IKbtiwfyEt1dQZtHu34+HQ/PRw9JT1CBogvszBjbJjSnNohscwyOIU6bd4mM6ao74TncM0WwKx0hDovJS7uIebjW50XRRLUmeEKj1f1oaz5E0BChjhvzM8auPLV+ipB3xRliNPjrW+xG7eM4OuWiaiJqK00p2a/lURTEB4GquUL/VYoVIqUBIwCYn84rItg2+yOupaYBlxAV3AQxOjotSdanVt8DMcTKzKv67RjefQuvLPirPYmHr9cnwnCE76IYHLYv65KvkjlVIU5Sz+TNtUQndOdqLI4YsMOWn8X/5grS/9cILis4LGJsAv/WHoo99/EqoTzIPNmhG+sr6so9ezJEzXVJH5Mi0ZmrhIyj40Eemw9lCxDY6s4I/HngaHZ5XHO9wo+qFECLsuDb/kzoOzW0m6rYJ4A7uQy9hBjCqOUUzagXlIDWoymZxx98SgD8Y2OUBgjwJlGsS9Q9Z6o3qt6wYkBcsTapFwuaC8zPny9v+2JJz9koFxexm8LIbJR1InlAyu4ROV7HCPkJ/AeDKO3Q+Z0cfWSYXRre+s3H6n41xYwZlS9ebWaic9c+01XZRvuInlanbeCoZt3zt1pO2gggYBIphpe5ZGgSI8Ryw+dbsX+GL44kpNk9StiR6SVJ5VGAXcPgeckV9GhAyzAp/Nvv75Zoy/2G51ncxz4hQGdNm9tgEsustlZ8HBjj3FnjHtESlCbb6QE6axkorq1UnkPqZiCGM1RllScgqrZCj3/lF9mtdRSBrHoaRGEP6ollaC6y3xgdeF/4ZYWcNCi6sykDx9Wdh5VGusR1bnxKZ8V+c/+S9AoA==
