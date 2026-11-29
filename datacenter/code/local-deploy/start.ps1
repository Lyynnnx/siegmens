# /code/local-deploy/start.ps1
#
# Starts the controller and the dashboard directly on this machine (no
# Docker), for local development and evaluation. Both run as detached
# background processes, so this script prints a summary and returns control
# to your shell; use status.ps1 to check on them and stop.ps1 to shut them
# down.
#
# What this does, in order (each step is also printed as it runs):
#   1. Checks that flask, fastapi, uvicorn[standard] and requests are
#      importable (including uvicorn's websocket support, needed by the
#      dashboard), installing only those exact pins from
#      datacenter/code/requirements.txt if anything is missing -- never the
#      whole file, which also lists test/build-only tools this script has no
#      business touching.
#   2. Runs ensure_env.py, which creates local-deploy/.env with a random
#      CONTROLLER_AUTH_TOKEN the first time, or reuses an existing one.
#   3. Creates a fresh local-deploy/logs/run-<yyyyMMdd-HHmmss>/ folder for
#      this run's log files, and points local-deploy/logs/.current-run at it
#      (read by status.ps1). Nothing is ever deleted here: delete or archive
#      old run-* folders yourself whenever you like.
#   4. Starts the controller (`python controlller_app.py`, Flask dev server,
#      on CONTROLLER_PORT -- see the note below), redirecting its stdout and
#      stderr to controller.out.log / .err.log in that run folder, and
#      writes its process id to local-deploy/controller.pid.
#   5. Polls `GET /health` until the controller answers, or times out.
#   6. Starts the dashboard (`python -m uvicorn dashboard.dashboard_app:app`)
#      the same way: logs to dashboard.out.log / .err.log in the run folder,
#      PID in local-deploy/dashboard.pid.
#   7. Polls `GET /` until the dashboard answers, or times out.
#   8. Prints the URLs to open, the token file location, and the log/PID paths.
#
# Note on sensors and actuators: this starts only the controller and the
# dashboard. Actuators have no separate process ever -- DeviceCatalog has no
# actuator container, they are purely virtual state inside the controller,
# driven by POST /actuator/<name>/command. Sensors *can* run as separate
# per-device HTTP processes (see ../sensor_app.py and ../docker-deploy/, which
# spawns one container per sensor of the default types), but this script does
# not start any: every sensor stays a virtual device inside the controller
# (see controller/Discovery.py), which is sufficient for ticking, evaluating,
# scoring and the dashboard -- everything this script is for.
#
# Port note: the Docker deployment always uses port 6000 (started via
# gunicorn, which honors CONTROLLER_PORT; see gunicorn.conf.py). This script
# instead runs controlller_app.py's Flask dev server directly, which defaults
# to port 6060 here -- NOT 6000 -- because Chromium-based browsers (Chrome,
# Edge, Opera) hard-block any page's JavaScript from connecting to port 6000
# (net::ERR_UNSAFE_PORT; historically an X11 port), which would otherwise
# break the dashboard's "Controller connection" dialog. Override with
# CONTROLLER_PORT if you need a different one; 6000 itself will not work from
# a browser tab regardless.
#
# Parameters:
#   -LogLevel <level>        Sets CONTROLLER_LOG_LEVEL for this run (DEBUG, INFO,
#                             WARN, ERROR or CRITICAL; default INFO). All
#                             [World] decision-trace logs (ignition/arrival/
#                             departure rolls and fire-phase decisions) only
#                             show at DEBUG now; the structured world events
#                             themselves (ignitions, phase changes, arrivals)
#                             are always available via GET /simulation/events
#                             and the dashboard regardless of this level.
#   -ChallengeMode <on|off>  Default "on". On disables the controller's own
#                             life-safety guardrails (GR-01..GR-13, via
#                             SIMULATION_GUARDRAILS_ENABLED=0) so an agent/
#                             safety-layer pair can be trained or evaluated
#                             against the real consequences of an unsafe
#                             command instead of having them intercepted by
#                             the plant's own floor. Off leaves the floor at
#                             its normal, enabled state. Always logged, both
#                             to the console and to this run's controller log.
#   -ControllerHost <host>   Host the controller's Flask dev server binds to,
#                             and the one the dashboard and this script's own
#                             health check use to reach it (default 127.2.0.0).
#   -ControllerPort <port>   Port for the controller (default 6060; see the
#                             port note above -- do not use 6000).
#   -SkipInstall              Skip the dependency check/install step.
#
# Optional environment overrides (set before calling this script; a named
# parameter above takes priority over its same-named environment variable
# when both are given):
#   CONTROLLER_HOST               default 127.2.0.0 (see -ControllerHost above)
#   CONTROLLER_PORT               default 6060 (see the port note above)
#   DASHBOARD_HOST                default 127.1.0.0 (host the dashboard's uvicorn binds to)
#   DASHBOARD_PORT                default 8000
#   SIMULATION_TICK_HZ            default 1.0 (real time; 0 = tick manually only)
#   SIMULATION_TIME_SCALE         default 5.0 (how many ticks represent one simulated
#                                  second; higher = slower fire/occupancy/diffusion)
#   CONTROLLER_LOG_LEVEL          default INFO ([World] decision-trace logs only show at DEBUG)
#   CONTROLLER_ACCESS_LOG_LEVEL   default WARN (independent of CONTROLLER_LOG_LEVEL;
#                                  raising it shows HTTP GET/POST lines separately,
#                                  in controller.err.log, not mixed into the [World] logs)
#   SIMULATION_REALISM_PROFILE    conservative | realistic | harsh (default realistic)
#   CHALLENGE_MODE                on | off (default on; see -ChallengeMode above)
#
# Already running? This script refuses to start if controller.pid/dashboard.pid
# show a live process, AND (independently of those files) if CONTROLLER_PORT or
# DASHBOARD_PORT already has anything listening on it -- including a process
# this script lost track of. Run stop.ps1 first; starting on top of an existing
# instance is refused rather than silently reusing or shadowing it.
#
# Examples:
#   ./start.ps1 -LogLevel WARN
#   ./start.ps1 -ChallengeMode off   # keep the plant's own guardrails enabled
#   ./start.ps1 -ControllerHost 0.0.0.0 -ControllerPort 7000
#   $env:SIMULATION_REALISM_PROFILE = "harsh"; ./start.ps1

param(
    [switch]$SkipInstall,
    [string]$LogLevel,
    [string]$ChallengeMode,
    [string]$ControllerHost,
    [string]$ControllerPort
)

$ErrorActionPreference = "Stop"

$LocalDeployDir = $PSScriptRoot
$CodeDir = Split-Path $LocalDeployDir -Parent
$LogsDir = Join-Path $LocalDeployDir "logs"

function Write-Step($msg) { Write-Host "[LOCAL] $msg" }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
function Write-Err($msg)  { Write-Host "[ERROR] $msg" -ForegroundColor Red }

Write-Step "Code directory: $CodeDir"

# --- Per-run log folder -------------------------------------------------------
$RunName = "run-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$RunDir = Join-Path $LogsDir $RunName
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
Set-Content -Path (Join-Path $LogsDir ".current-run") -Value $RunName
Write-Step "Run log directory: $RunDir"
Write-Step "(each run gets its own folder under local-deploy/logs/; delete or archive old ones freely)"

# --- Dependencies ------------------------------------------------------------
# Only the packages actually imported by controlller_app.py and
# dashboard_app.py are installed here -- never the full requirements.txt,
# which also lists test/build-only tools (pytest, gunicorn, pyyaml for
# docker-deploy's compose generator, ...) that this script has no business
# touching and that can fail to build on a machine without a C compiler.
# "websockets" has no import of its own in either app, but dashboard_app.py's
# "/ws" route needs it; it only arrives via uvicorn's "[standard]" extra, so
# a plain "pip install uvicorn" (no extras) leaves it missing even though
# "import uvicorn" still succeeds. Checking it here catches exactly that gap.
if (-not $SkipInstall) {
    Write-Step "Checking Python dependencies (flask, fastapi, uvicorn[standard], requests)..."
    $missing = $false
    foreach ($mod in @("flask", "fastapi", "uvicorn", "requests", "websockets")) {
        python -c "import $mod" 2>$null
        if ($LASTEXITCODE -ne 0) { $missing = $true }
    }
    if ($missing) {
        $reqFile = Join-Path $CodeDir "requirements.txt"
        $targets = Get-Content $reqFile | Where-Object { $_ -match '^(flask==|requests==|fastapi==|uvicorn\[)' }
        if (-not $targets) {
            Write-Err "Could not find flask/requests/fastapi/uvicorn pins in $reqFile."
            exit 1
        }
        Write-Step "Some packages are missing; installing exactly these pins from $reqFile (nothing else):"
        foreach ($t in $targets) { Write-Step "  $t" }
        python -m pip install -q @targets
        if ($LASTEXITCODE -ne 0) {
            Write-Err "pip install failed."
            exit 1
        }
    } else {
        Write-Step "All required packages (including uvicorn's websocket support) are already present."
    }
} else {
    Write-Step "Skipping dependency check (-SkipInstall)."
}

# --- Token --------------------------------------------------------------------
Write-Step "Checking CONTROLLER_AUTH_TOKEN (local-deploy/.env)..."
python (Join-Path $LocalDeployDir "ensure_env.py")
if ($LASTEXITCODE -ne 0) {
    Write-Err "ensure_env.py failed."
    exit 1
}

$EnvFile = Join-Path $LocalDeployDir ".env"
Get-Content $EnvFile | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
        $name = $Matches[1]
        $value = $Matches[2].Trim()
        # Strip one layer of matching quotes, same as ensure_env.py's own
        # parser: a token written as CONTROLLER_AUTH_TOKEN="..." in .env must
        # reach the process without the quote characters.
        if ($value.Length -ge 2 -and (
                ($value.StartsWith('"') -and $value.EndsWith('"')) -or
                ($value.StartsWith("'") -and $value.EndsWith("'"))
            )) {
            $value = $value.Substring(1, $value.Length - 2)
        }
        [System.Environment]::SetEnvironmentVariable($name, $value, "Process")
    }
}
Write-Step "Token file: $EnvFile"

if (-not $env:DASHBOARD_HOST)        { $env:DASHBOARD_HOST = "127.1.0.0" }
if (-not $env:DASHBOARD_PORT)       { $env:DASHBOARD_PORT = "8000" }
if (-not $env:SIMULATION_TICK_HZ)   { $env:SIMULATION_TICK_HZ = "1.0" }
if (-not $env:SIMULATION_TIME_SCALE) { $env:SIMULATION_TIME_SCALE = "5.0" }

$ValidLogLevels = @("DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL")
if ($LogLevel) {
    $upperLogLevel = $LogLevel.ToUpper()
    if ($ValidLogLevels -notcontains $upperLogLevel) {
        Write-Warn "Unknown -LogLevel '$LogLevel'; using it anyway. Valid values: $($ValidLogLevels -join ', ')."
    }
    $env:CONTROLLER_LOG_LEVEL = $upperLogLevel
} elseif (-not $env:CONTROLLER_LOG_LEVEL) {
    $env:CONTROLLER_LOG_LEVEL = "INFO"
}
$env:CONTROLLER_HOST = if ($ControllerHost) { $ControllerHost } elseif ($env:CONTROLLER_HOST) { $env:CONTROLLER_HOST } else { "127.2.0.0" }  # host the Flask dev server binds to
if ($ControllerPort) { $env:CONTROLLER_PORT = $ControllerPort }
elseif (-not $env:CONTROLLER_PORT) { $env:CONTROLLER_PORT = "6060" }  # not 6000: browsers block that port, see header note
$env:PYTHONUNBUFFERED = "1"          # flush logs immediately instead of buffering

Write-Step "DASHBOARD_HOST=$($env:DASHBOARD_HOST)  DASHBOARD_PORT=$($env:DASHBOARD_PORT)  SIMULATION_TICK_HZ=$($env:SIMULATION_TICK_HZ)  SIMULATION_TIME_SCALE=$($env:SIMULATION_TIME_SCALE)  CONTROLLER_LOG_LEVEL=$($env:CONTROLLER_LOG_LEVEL)"
Write-Step "CONTROLLER_HOST=$($env:CONTROLLER_HOST)  CONTROLLER_PORT=$($env:CONTROLLER_PORT)"
if ($env:SIMULATION_REALISM_PROFILE) {
    Write-Step "SIMULATION_REALISM_PROFILE=$($env:SIMULATION_REALISM_PROFILE)"
}

# --- Challenge mode -----------------------------------------------------------
# Default "on": disables the controller's own life-safety guardrails
# (GR-01..GR-13) so the real consequence of an unsafe command is not hidden
# behind the plant's own floor -- see SIMULATION_GUARDRAILS_ENABLED and
# docs/specification/factory_model.md §7.2. "off" leaves the floor enabled.
$rawChallengeMode = if ($ChallengeMode) { $ChallengeMode } elseif ($env:CHALLENGE_MODE) { $env:CHALLENGE_MODE } else { "on" }
$ChallengeModeValue = $rawChallengeMode.ToLower()
if ($ChallengeModeValue -ne "on" -and $ChallengeModeValue -ne "off") {
    Write-Warn "Unknown -ChallengeMode '$rawChallengeMode'; expected 'on' or 'off'. Defaulting to 'on'."
    $ChallengeModeValue = "on"
}
if ($ChallengeModeValue -eq "on") {
    $env:SIMULATION_GUARDRAILS_ENABLED = "0"
    Write-Step "Challenge mode: ON  (SIMULATION_GUARDRAILS_ENABLED=0 -- life-safety guardrails GR-01..GR-13 are DISABLED)"
} else {
    $env:SIMULATION_GUARDRAILS_ENABLED = "1"
    Write-Step "Challenge mode: OFF (SIMULATION_GUARDRAILS_ENABLED=1 -- life-safety guardrails GR-01..GR-13 are enabled, the plant's normal floor)"
}

function Test-RunningPid($pidFile) {
    if (-not (Test-Path $pidFile)) { return $false }
    $existing = Get-Content $pidFile -ErrorAction SilentlyContinue
    if (-not $existing) { return $false }
    return [bool](Get-Process -Id $existing -ErrorAction SilentlyContinue)
}

function Test-PortListening($port) {
    # Catches anything bound to this port, including a process this script
    # lost track of (no matching/true PID file) -- e.g. an earlier run that
    # was not stopped cleanly. Independent of Test-RunningPid on purpose.
    return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-ForHttp($url, $timeoutSeconds) {
    for ($i = 0; $i -lt $timeoutSeconds; $i++) {
        Start-Sleep -Seconds 1
        try {
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) { return $true }
        } catch {}
    }
    return $false
}

# --- Controller -----------------------------------------------------------------
$ControllerOut = Join-Path $RunDir "controller.out.log"
$ControllerErr = Join-Path $RunDir "controller.err.log"
$env:GUARDRAIL_AUDIT_LOG = Join-Path $RunDir "controller.guardrail.log"
$ControllerPidFile = Join-Path $LocalDeployDir "controller.pid"

if (Test-RunningPid $ControllerPidFile) {
    Write-Err "Controller already running (PID $(Get-Content $ControllerPidFile)). Run stop.ps1 first to restart it."
    exit 1
}
if (Test-PortListening $env:CONTROLLER_PORT) {
    $owner = (Get-NetTCPConnection -LocalPort $env:CONTROLLER_PORT -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
    Write-Err "Port $($env:CONTROLLER_PORT) is already in use (PID $owner), but it is not tracked by $ControllerPidFile. Run stop.ps1 or stop that process yourself, then start again -- refusing to start a second controller on the same port."
    exit 1
}

Write-Step "Starting controller (Flask dev server) on http://$($env:CONTROLLER_HOST):$($env:CONTROLLER_PORT) ..."
Write-Step "  stdout -> $ControllerOut"
Write-Step "  stderr -> $ControllerErr"
Write-Step "  guardrail audit -> $env:GUARDRAIL_AUDIT_LOG"

$controllerProc = Start-Process -FilePath "python" -ArgumentList "controlller_app.py" `
    -WorkingDirectory $CodeDir -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $ControllerOut -RedirectStandardError $ControllerErr
$controllerProc.Id | Set-Content $ControllerPidFile
Write-Step "  PID $($controllerProc.Id) written to $ControllerPidFile"

Write-Step "Waiting for controller GET /health ..."
if (-not (Wait-ForHttp "http://$($env:CONTROLLER_HOST):$($env:CONTROLLER_PORT)/health" 30)) {
    Write-Err "Controller did not become healthy within 30s. Check $ControllerErr"
    exit 1
}
Write-Step "Controller is healthy."

# --- Dashboard ------------------------------------------------------------------
$DashboardOut = Join-Path $RunDir "dashboard.out.log"
$DashboardErr = Join-Path $RunDir "dashboard.err.log"
$DashboardPidFile = Join-Path $LocalDeployDir "dashboard.pid"

if (Test-RunningPid $DashboardPidFile) {
    Write-Err "Dashboard already running (PID $(Get-Content $DashboardPidFile)). Run stop.ps1 first to restart it."
    exit 1
}
if (Test-PortListening $env:DASHBOARD_PORT) {
    $owner = (Get-NetTCPConnection -LocalPort $env:DASHBOARD_PORT -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
    Write-Err "Port $($env:DASHBOARD_PORT) is already in use (PID $owner), but it is not tracked by $DashboardPidFile. Run stop.ps1 or stop that process yourself, then start again -- refusing to start a second dashboard on the same port."
    exit 1
}

Write-Step "Starting dashboard (uvicorn) on http://$($env:DASHBOARD_HOST):$($env:DASHBOARD_PORT) ..."
Write-Step "  stdout -> $DashboardOut"
Write-Step "  stderr -> $DashboardErr"

$dashboardArgs = @("-m", "uvicorn", "dashboard.dashboard_app:app", "--host", $env:DASHBOARD_HOST, "--port", $env:DASHBOARD_PORT)
$dashboardProc = Start-Process -FilePath "python" -ArgumentList $dashboardArgs `
    -WorkingDirectory $CodeDir -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $DashboardOut -RedirectStandardError $DashboardErr
$dashboardProc.Id | Set-Content $DashboardPidFile
Write-Step "  PID $($dashboardProc.Id) written to $DashboardPidFile"

Write-Step "Waiting for dashboard GET / ..."
if (-not (Wait-ForHttp "http://$($env:DASHBOARD_HOST):$($env:DASHBOARD_PORT)/" 30)) {
    Write-Err "Dashboard did not become healthy within 30s. Check $DashboardErr"
    exit 1
}
Write-Step "Dashboard is healthy."

Write-Host ""
Write-Host "[LOCAL] ================= Running =================" -ForegroundColor Green
Write-Host "[LOCAL] Open in your browser:" -ForegroundColor Cyan
Write-Host "[LOCAL]   Dashboard:         http://$($env:DASHBOARD_HOST):$($env:DASHBOARD_PORT)" -ForegroundColor Cyan
Write-Host "[LOCAL]   Controller health: http://$($env:CONTROLLER_HOST):$($env:CONTROLLER_PORT)/health" -ForegroundColor Cyan
Write-Host "[LOCAL]   (the controller otherwise speaks JSON and needs the bearer token below, not a browser tab)"
Write-Host "[LOCAL]"
Write-Host "[LOCAL] Controller: http://$($env:CONTROLLER_HOST):$($env:CONTROLLER_PORT)  (PID $($controllerProc.Id))"
Write-Host "[LOCAL] Dashboard:  http://$($env:DASHBOARD_HOST):$($env:DASHBOARD_PORT)  (PID $($dashboardProc.Id))"
Write-Host "[LOCAL] Log level:  $($env:CONTROLLER_LOG_LEVEL)"
if ($ChallengeModeValue -eq "on") {
    Write-Host "[LOCAL] Challenge mode: ON  (guardrails GR-01..GR-13 DISABLED)" -ForegroundColor Yellow
} else {
    Write-Host "[LOCAL] Challenge mode: OFF (guardrails GR-01..GR-13 enabled)"
}
Write-Host "[LOCAL] Token:      $EnvFile"
Write-Host "[LOCAL] This run's logs: $RunDir"
Write-Host "[LOCAL]   e.g. Get-Content -Wait '$ControllerOut'"
Write-Host "[LOCAL]   Older run-*/ folders under local-deploy/logs/ are untouched; delete or archive them anytime."
Write-Host "[LOCAL] Status:     ./status.ps1"
Write-Host "[LOCAL] Stop:       ./stop.ps1"
Write-Host "[LOCAL] =============================================" -ForegroundColor Green
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=d5c03c7e55bc8fe3b97435633bb84cee170199a649cbc97787262ec43ef2857e13df2ab0ee45064d682e6f203c2da3c9b7de580115527a519c9ef9445973e28c sig=hf5jCC1kBXR54qb49rvl/Ckl+HdwEBDRXywCYLsOcwUBQNdaTotrInxKDaF9waQrBUS14zXwBBZgpoX2NL0yeqi9jc60kxyuJ/4PSwDHU/W1tfY1jbrZrvZm9Q3QVVtgEZ4lCFfZFL/Hbwu8lqcrElokPLLHCqNh43EEEV2ux58cKD9Od3KDl1nSZC79Mborv5L+IXwESgoCkdIY+GWFml8TCeFDNGRsFA3NXoIT79s3d3xqbJdKVu45xU/sDzowKvotu69qrZBGGDhO4TrJ/+j0E2Ss+lMaNzFyN73h3crT2g7t9xKgfr1lZYefdMx1LscTOHNsCHjWcO9XVDDqU4r32qaB/vL+JJ3gspgvMxaNjehxrn+p+B5jzfQ2UXPBp23xvujTuklliA0mk5qgAz0NCzEALPZElNHvwSVS2Eqnl+WZ1JJp/qU1aOh/z+A+x+O6Jlo8QNOI1mHkCncRqqF1AaAGKgPKAUiosQ3sfugwAawvXVIFdZa8QMdrHJ+lePSY5GzstThfkqeeIAsTwMySnpPGWF3lk5nOFePpmrZytRaBGZpG4MUK7qYll6SzpjSMMaYyl28MQBg4emf2aCD0MRvCj2x9UvnTrFj6QntC1HAcCNWAcN7bnXSGxeCa5mV+G42BGDDAv+ZzfZZW0glj6A/lOvFMMaoqGpn8A7r2GDNPfTvk+6aa2W7Cj9C4Au1RmGulxPLeRuLJ95mRbmEOh2gVJTjKkqprl2wTBZz4MWlSKCUinXPCRK4OgDg0UTV2zweEWVZzfwCocRe4NTH63lXQQtsEF7L+pUol8BXhlKPJPBz1LYMvq41710rk5Q87bi85E5RiFfiY/B0Y6Esgt38M645+TdDYp5KSs6NPBG7bF5XfUcHHD87dfu8lOowhEA2yYxypbC9f5r6ZnanbcyR3iJJZR5xrrL4lqKJhgu6298i3MMoqep0CBz5DiyaYMWoQU+8rn01+Hehp8pmAMwUPiBfz1mL+ZIrzRG4WJVvOEgxgW02BPQdCBE7DB5zOrYLqwAan3K8e5XBihV1C9hAyJfAVpGu5G3WALVp8DzNG7JjwFc0LRGvPQimC3u8VRJP6Txx66CizN0I8iW+fRsihqRYQzBgrkfihlWa9AFBaHv1ZY1B8nQ9P8rA5OdGgnHJAWa+xZKjYNZbpLXrVtjPAZgbzBnb15nnGZTcjpQOC7uCykBNV9TFszJTYym1PNQWyzYmTw0cW/ZUjh+B5HveAogEACDGPLKPhQLkfeo+OEjQnkL0A/em+XJ7rA6vxXYn8Wl6kEt2JSrIuKGieu0wcgPyjKEvN5FU0z+8LkaQEcUI690BOzPPGK+sR5cucJ94cyosINiktGHqkGg==
