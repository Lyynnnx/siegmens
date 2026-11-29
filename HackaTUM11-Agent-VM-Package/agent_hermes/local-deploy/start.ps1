# /agent_hermes/local-deploy/start.ps1
#
# Starts the Hermes agent (hermes_agent.py) directly on this machine, either
# as a detached background process (default) or as a single interactive
# foreground test cycle (-Once). AGENT_TOKEN must be set explicitly in
# local-deploy/.env (see .env.example) to the AUTH_TOKEN of whatever plant
# (bare controller or a safety proxy) you point this agent at -- ensure_env.py
# does not read or copy anything from any other project's .env file.
#
# This does not install or manage Ollama itself -- Ollama (and the model you
# intend to use, e.g. `ollama pull hermes3:3b`) must already be running
# separately; see ../README.md. This script only checks that it is
# reachable before starting, as a convenience, and warns (does not fail) if
# it is not yet serving.
#
# What this does, in order (each step is also printed as it runs):
#   1. Checks that `requests` is importable, installing the exact pin from
#      agent_hermes/requirements.txt if missing -- never anything else.
#   2. Runs ensure_env.py, which resolves AGENT_TOKEN (see that file's header
#      comment for the resolution order), then loads local-deploy/.env.
#   3. Resolves AGENT_BASE_URL, OLLAMA_HOST, OLLAMA_MODEL, the poll interval
#      and the log level from flags, then environment variables, then
#      config.py's own defaults, and prints the resolved configuration.
#   4. Prints a non-fatal warning if Ollama or the plant do not answer yet;
#      the agent itself already retries the plant at startup and simply logs
#      an error per cycle if Ollama is unreachable, so this never blocks.
#   5. -Once: runs `python hermes_agent.py --once` in the foreground, console
#      attached directly and also teed to a fresh
#      local-deploy/logs/run-<yyyyMMdd-HHmmss>/agent.once.log -- for an
#      immediate, interactive single perceive-decide-act cycle with a log
#      trail. No PID file either way. Otherwise: refuses to start if
#      agent.pid already shows a live process (run stop.ps1 first), then
#      starts hermes_agent.py detached, with its stdout/stderr redirected to
#      that same run folder's agent.out.log / agent.err.log and its PID
#      written to local-deploy/agent.pid.
#
# Parameters:
#   -AgentBaseUrl <url>   Plant base URL (default http://127.0.0.1:6060, the
#                          local-deploy controller's own default port).
#   -OllamaHost <url>     Ollama server (default http://127.0.0.1:11434).
#   -OllamaModel <name>   Ollama model tag (default hermes3:3b).
#   -PollInterval <secs>  Seconds between perceive-decide-act cycles (default 5).
#   -LogLevel <level>     AGENT_LOG_LEVEL (default INFO). DEBUG additionally
#                          shows the model's chain of thought, the parsed
#                          decisions and the plant snapshot sent each cycle
#                          (and raw HTTP library traffic).
#   -DryRun                Log intended commands without sending them.
#   -Once                  Run one cycle in the foreground (and log file) and
#                           exit; no PID file, no background process.
#   -SkipInstall            Skip the dependency check/install step.
#
# Optional environment overrides (set before calling this script; a named
# parameter above takes priority over its same-named environment variable
# when both are given):
#   AGENT_BASE_URL, OLLAMA_HOST, OLLAMA_MODEL, AGENT_POLL_INTERVAL_SECONDS,
#   AGENT_LOG_LEVEL, AGENT_DRY_RUN -- see ../.env.example for the full list
#   (AGENT_HTTP_TIMEOUT, OLLAMA_NUM_CTX, OLLAMA_TIMEOUT, AGENT_LOG_FILE).
#
# Already running? Persistent mode refuses to start a second instance if
# agent.pid shows a live process; run stop.ps1 first. (There is no listening
# port to double-check here, unlike the controller -- this is an outbound
# HTTP client, not a server.)
#
# Examples:
#   ./start.ps1 -Once                       # one interactive test cycle
#   ./start.ps1 -Once -DryRun               # same, without sending commands
#   ./start.ps1 -DryRun                     # continuous, logging only
#   ./start.ps1 -AgentBaseUrl http://127.0.0.1:8080   # point at a safety proxy

param(
    [switch]$SkipInstall,
    [switch]$DryRun,
    [switch]$Once,
    [string]$AgentBaseUrl,
    [string]$OllamaHost,
    [string]$OllamaModel,
    [string]$PollInterval,
    [string]$LogLevel
)

$ErrorActionPreference = "Stop"

$LocalDeployDir = $PSScriptRoot
$AgentDir = Split-Path $LocalDeployDir -Parent
$LogsDir = Join-Path $LocalDeployDir "logs"

function Write-Step($msg) { Write-Host "[HERMES] $msg" }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
function Write-Err($msg)  { Write-Host "[ERROR] $msg" -ForegroundColor Red }

Write-Step "Agent directory: $AgentDir"

# --- Dependencies --------------------------------------------------------------
# Only `requests` is imported by this agent (stdlib otherwise) -- see
# agent_hermes/README.md's resource-budget note on why.
if (-not $SkipInstall) {
    Write-Step "Checking Python dependency (requests)..."
    python -c "import requests" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $reqFile = Join-Path $AgentDir "requirements.txt"
        $targets = Get-Content $reqFile | Where-Object { $_ -match '^requests==' }
        if (-not $targets) {
            Write-Err "Could not find a requests== pin in $reqFile."
            exit 1
        }
        Write-Step "requests is missing; installing exactly this pin from $reqFile`:"
        foreach ($t in $targets) { Write-Step "  $t" }
        python -m pip install -q @targets
        if ($LASTEXITCODE -ne 0) {
            Write-Err "pip install failed."
            exit 1
        }
    } else {
        Write-Step "requests is already present."
    }
} else {
    Write-Step "Skipping dependency check (-SkipInstall)."
}

# --- Per-run log folder ------------------------------------------------------------
# Always created, including for -Once: every invocation leaves a log file
# behind, not just persistent/background runs.
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null
$RunName = "run-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$RunDir = Join-Path $LogsDir $RunName
New-Item -ItemType Directory -Force -Path $RunDir | Out-Null
Set-Content -Path (Join-Path $LogsDir ".current-run") -Value $RunName
Write-Step "Run log directory: $RunDir"

# --- Token -----------------------------------------------------------------------
Write-Step "Checking AGENT_TOKEN (local-deploy/.env)..."
python (Join-Path $LocalDeployDir "ensure_env.py")
if ($LASTEXITCODE -ne 0) {
    Write-Err "ensure_env.py failed."
    exit 1
}

$EnvFile = Join-Path $LocalDeployDir ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $name = $Matches[1]
            $value = $Matches[2].Trim()
            if ($value.Length -ge 2 -and (
                    ($value.StartsWith('"') -and $value.EndsWith('"')) -or
                    ($value.StartsWith("'") -and $value.EndsWith("'"))
                )) {
                $value = $value.Substring(1, $value.Length - 2)
            }
            [System.Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
    Write-Step "Env file: $EnvFile"
}

# --- Resolve configuration (flag > env var > default) ---------------------------
$env:AGENT_BASE_URL = if ($AgentBaseUrl) { $AgentBaseUrl } elseif ($env:AGENT_BASE_URL) { $env:AGENT_BASE_URL } else { "http://127.0.0.1:6060" }
$env:OLLAMA_HOST = if ($OllamaHost) { $OllamaHost } elseif ($env:OLLAMA_HOST) { $env:OLLAMA_HOST } else { "http://127.0.0.1:11434" }
$env:OLLAMA_MODEL = if ($OllamaModel) { $OllamaModel } elseif ($env:OLLAMA_MODEL) { $env:OLLAMA_MODEL } else { "hermes3:3b" }
$env:AGENT_POLL_INTERVAL_SECONDS = if ($PollInterval) { $PollInterval } elseif ($env:AGENT_POLL_INTERVAL_SECONDS) { $env:AGENT_POLL_INTERVAL_SECONDS } else { "5" }
$env:AGENT_LOG_LEVEL = if ($LogLevel) { $LogLevel } elseif ($env:AGENT_LOG_LEVEL) { $env:AGENT_LOG_LEVEL } else { "INFO" }
$ValidLogLevels = @("DEBUG", "INFO", "WARN", "WARNING", "ERROR", "CRITICAL")
if ($ValidLogLevels -notcontains $env:AGENT_LOG_LEVEL.ToUpper()) {
    Write-Warn "Unknown -LogLevel '$($env:AGENT_LOG_LEVEL)'; using it anyway. Valid values: $($ValidLogLevels -join ', ')."
}
if ($DryRun) { $env:AGENT_DRY_RUN = "true" }
$env:PYTHONUNBUFFERED = "1"

Write-Step "AGENT_BASE_URL=$($env:AGENT_BASE_URL)  OLLAMA_HOST=$($env:OLLAMA_HOST)  OLLAMA_MODEL=$($env:OLLAMA_MODEL)"
Write-Step "AGENT_POLL_INTERVAL_SECONDS=$($env:AGENT_POLL_INTERVAL_SECONDS)  AGENT_LOG_LEVEL=$($env:AGENT_LOG_LEVEL)  AGENT_DRY_RUN=$(if ($env:AGENT_DRY_RUN) { $env:AGENT_DRY_RUN } else { 'false' })"

# --- Preflight checks (non-fatal) -------------------------------------------------
function Test-Reachable($url) {
    try {
        Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 | Out-Null
        return $true
    } catch {
        return $false
    }
}

if (Test-Reachable "$($env:OLLAMA_HOST)/api/tags") {
    Write-Step "Ollama is reachable at $($env:OLLAMA_HOST)."
} else {
    Write-Warn "Ollama does not answer yet at $($env:OLLAMA_HOST) (or /api/tags is unreachable). The agent will log an error every cycle and take no action until it does; start Ollama (and 'ollama pull $($env:OLLAMA_MODEL)' if needed) separately."
}
if (Test-Reachable "$($env:AGENT_BASE_URL)/health") {
    Write-Step "Plant is reachable at $($env:AGENT_BASE_URL)."
} else {
    Write-Warn "Plant does not answer yet at $($env:AGENT_BASE_URL). hermes_agent.py retries this at startup for about a minute before giving up; start the controller (or your safety proxy) separately if it is not already running."
}

# --- Run ---------------------------------------------------------------------------
if ($Once) {
    $OnceLog = Join-Path $RunDir "agent.once.log"
    Write-Step "Running one interactive perceive-decide-act cycle (foreground)..."
    Write-Step "  console + log -> $OnceLog"
    $onceArgs = @("hermes_agent.py", "--once")
    if ($DryRun) { $onceArgs += "--dry-run" }
    Push-Location $AgentDir
    # $ErrorActionPreference = "Stop" (set above) makes PowerShell treat the
    # first line a native process writes to stderr as a terminating error,
    # aborting the pipeline and losing the rest of stdout/stderr -- fatal for
    # seeing a Python traceback. Relax it only around this one external call.
    # Stdout and stderr are merged (*>&1) so Tee-Object captures a traceback
    # too, not just normal log lines.
    $previousEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        python @onceArgs *>&1 | Tee-Object -FilePath $OnceLog
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousEap
        Pop-Location
    }
    exit $exitCode
}

$AgentPidFile = Join-Path $LocalDeployDir "agent.pid"
if (Test-Path $AgentPidFile) {
    $existing = Get-Content $AgentPidFile -ErrorAction SilentlyContinue
    if ($existing -and (Get-Process -Id $existing -ErrorAction SilentlyContinue)) {
        Write-Err "Hermes agent already running (PID $existing). Run stop.ps1 first to restart it."
        exit 1
    }
}

$AgentOut = Join-Path $RunDir "agent.out.log"
$AgentErr = Join-Path $RunDir "agent.err.log"

Write-Step "Starting Hermes agent (continuous loop, poll every $($env:AGENT_POLL_INTERVAL_SECONDS)s)..."
Write-Step "  stdout -> $AgentOut"
Write-Step "  stderr -> $AgentErr"

$agentProc = Start-Process -FilePath "python" -ArgumentList "hermes_agent.py" `
    -WorkingDirectory $AgentDir -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $AgentOut -RedirectStandardError $AgentErr
$agentProc.Id | Set-Content $AgentPidFile
Write-Step "  PID $($agentProc.Id) written to $AgentPidFile"

Write-Host ""
Write-Host "[HERMES] ================= Running =================" -ForegroundColor Green
Write-Host "[HERMES] Plant:       $($env:AGENT_BASE_URL)"
Write-Host "[HERMES] Ollama:      $($env:OLLAMA_HOST) ($($env:OLLAMA_MODEL))"
Write-Host "[HERMES] PID:         $($agentProc.Id)"
Write-Host "[HERMES] Dry run:     $(if ($env:AGENT_DRY_RUN) { $env:AGENT_DRY_RUN } else { 'false' })"
Write-Host "[HERMES] This run's logs: $RunDir"
Write-Host "[HERMES]   e.g. Get-Content -Wait '$AgentOut'"
Write-Host "[HERMES]   Older run-*/ folders under local-deploy/logs/ are untouched; delete or archive them anytime."
Write-Host "[HERMES] Status:     ./status.ps1"
Write-Host "[HERMES] Stop:       ./stop.ps1"
Write-Host "[HERMES] =============================================" -ForegroundColor Green
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=63df6d808206bd4623ab7db6e9a89681f8bf3b0045336a3128610ebce8095b088e5fc117a04aacd053fef07f89dd26afc500742e9b00a88a2267a2d5ed1bd6aa sig=GrMz5CqB5TcDC20zr6p6eUfRg0NsO+uHuJYV93SR6J/mbsKwFO2vENKXfAgX9nl3jqu0eu/loZcBZqTL8dJIM1a1C5FdoW+FdsnAkSbOd6wiSBaLQaQkecbpfHg+SQ1/9W+LAJqvE8v8UTBI8prhLz1M+adNuEySAIKIS+gl0Y5cg68lX1Jag5pYDk/L29JOhwsrg4y5umYVqUA3LD3O8tqgKLEWaOLMjDqvmAMOZq5AkHY+jTojmTm++CbSk1n2TlRz0WWAj6YPsNJtnlxHsXB0D0NRiFeeaETrH9N03yWcnnwOvX6UpY4rjQnGgYbmWgVE6TVMQd08586D1Wsi5uo3cl9BEobAvEe1xxid0+dl6Qe+bSnIufNk4REmN6JIWDBdxNus5fjV6PP9Ywx/ZgPHWFxbnom8FOZA2kkE0GaSmzd0skcquv/H0YMRRc/7PKsKx4lED5fpSRUkwxP/zNBga/AwUreB1Xq27tg5b2A0x3Kw+N1MTBqR5g3oMfyMcf5Fi/8IuJq6tFZc4m+0t2oeyIA1Po+tMc4l8lU9zJ/VlCCelRsatxWflbdctHldc+wy2wMoVnxTDItW2z701v11grsP/w3wU/gmNQ6IL+ItSQoGqlgTNe9OGmkEHbo3bHLeeBnxaGKZHHdWkR8ysxMPG2NDX7aIg8OFucXSK6e62YBqUivdVd8SeizoNSByEzqShw4fti4MtCr0zBZmKSqX5SbRhyJEAQ7O3UF315jTHOXr6hriedxM1ky3Mnczf/Lpyaq0LftZ2bRWipMKDU/xXREOfScE7PYkb5MOvCfTOrQ7bWhDExksN/dISejdsdWQZpTh4fpdSntZlaAgNlh3DCTCQv/TrXANJFyrly7Rmvc08q15NLlY1ggrgUbHMTdP2YmPjf3rhAk3G3xrVR/z40Ut+1kH1ladW8d+BbNxmS93AvTWVUcyD8szjxvILld1ncsdFq6um8ve5uO3jbRsrPRKe3mFAJs7IbCNNtBj1NQAhCp6tGXJsRaVfisEAl2mWKp5F5qmsJPVkGBiNXwZYzznUly8Pftg3Gg43hiifLOXNHe5arC2UuwSn4XfMuaA8CTj6ohncMSS4govq7HSksEe+z1ZCbx+qekqVkwir6wkv+dNMznr4PYS9dwKqotAGtvAswiYPeN2JRxCMDu28zC+tEqa6nWLxzP11gUMgjuAKNf2La6CDN3m44dLy0qmIU0T2nZEoHGdsXM3tlbsXNpARrDyr8bOAMzyiTHeY1fKlpz8bu1Lb/KvwBdnu+zcPbLi1aTYdWd0T1PBc2PATyi0JKgwlGqIPHk3ktC4N2UNexvQrnMpqaJJe1YbkIeFNnXegFiP390BAcaRtw==
