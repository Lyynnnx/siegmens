# /code/local-deploy/status.ps1
#
# Reports whether the controller and dashboard started by start.ps1 are
# running (by PID file + process check) and reachable (by HTTP GET), prints
# the URLs to open, and lists the current run's log files (plus how many
# older run-*/ folders exist under local-deploy/logs/). Does not start, stop
# or delete anything.
#
# Honors the same CONTROLLER_HOST/CONTROLLER_PORT (default 127.2.0.0:6060) and
# DASHBOARD_HOST/DASHBOARD_PORT (default 127.1.0.0:8000) overrides as
# start.ps1; see start.ps1's header note on why the controller's local
# default port is 6060, not Docker's 6000.

$LocalDeployDir = $PSScriptRoot
$LogsDir = Join-Path $LocalDeployDir "logs"
$ControllerHost = if ($env:CONTROLLER_HOST) { $env:CONTROLLER_HOST } else { "127.2.0.0" }
$ControllerPort = if ($env:CONTROLLER_PORT) { $env:CONTROLLER_PORT } else { "6060" }
$DashboardHost = if ($env:DASHBOARD_HOST) { $env:DASHBOARD_HOST } else { "127.1.0.0" }
$DashboardPort = if ($env:DASHBOARD_PORT) { $env:DASHBOARD_PORT } else { "8000" }

function Write-Step($msg) { Write-Host "[LOCAL] $msg" }

function Report($name, $pidFile, $url) {
    $running = $false
    $targetPid = $null
    if (Test-Path $pidFile) {
        $targetPid = Get-Content $pidFile -ErrorAction SilentlyContinue
        if ($targetPid -and (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {
            $running = $true
        }
    }

    $reachable = $false
    try {
        $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2
        $reachable = ($resp.StatusCode -eq 200)
    } catch {}

    $processState = if ($running) { "running (PID $targetPid)" } else { "not running" }
    $httpState = if ($reachable) { "reachable" } else { "not reachable" }
    Write-Host "[LOCAL] $name : process $processState, $url $httpState"
}

Report "Controller" (Join-Path $LocalDeployDir "controller.pid") "http://$($ControllerHost):$ControllerPort/health"
Report "Dashboard " (Join-Path $LocalDeployDir "dashboard.pid")  "http://$($DashboardHost):$DashboardPort/"

Write-Host ""
Write-Host "[LOCAL] Open in your browser:" -ForegroundColor Cyan
Write-Host "[LOCAL]   Dashboard:         http://$($DashboardHost):$DashboardPort" -ForegroundColor Cyan
Write-Host "[LOCAL]   Controller health: http://$($ControllerHost):$ControllerPort/health" -ForegroundColor Cyan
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
        Write-Host "[LOCAL]   $($_.FullName)  ($([math]::Round($_.Length / 1KB, 1)) KB, last write $($_.LastWriteTime))"
    }
} else {
    Write-Step "No run logs found yet under $LogsDir (nothing started with start.ps1 here)."
}

if (Test-Path $LogsDir) {
    $allRuns = Get-ChildItem $LogsDir -Directory -Filter "run-*" -ErrorAction SilentlyContinue
    $olderCount = [Math]::Max(0, $allRuns.Count - 1)
    if ($olderCount -gt 0) {
        Write-Step "$olderCount older run-*/ folder(s) also under $LogsDir -- delete or archive freely."
    }
}
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=489765cb09ab0670ca8118b26be2c9475879b0f8bed55a107f68335e016d2c3ddc7da9dc63173db53ff49599a4264395859571ed72f49532c8b2b67cd9233862 sig=UC8Q+MoNG4bcm3kqwUJSvyX2bzb+yNBorzqPCFq7MOQZr1D+0sZ9X2B/jDxikh3+FuX7zPXREvIYcX6OT5ZJCvTin96xsc05gsGU9k+7uhu+84YRYJaYIDcGH9Bysw153IkaXgy1drVf2REWxLqVi6HBy+eUv6bgoPMWc4ZEPfJIi86AWMtgDi9Jc79KZfjrKrBly7dvVW1DSjynukFYaY5sIAIh20IEXyZMV2bzOKRJE3BLkDOc3ZGjl9TQN+isEiXLRPjO3nhKgtYKPGA3iQbZB4uRWZbg8/LqXLX4VNfEt/AJ2P1Vwwcpe5q6G1R22cXcHOtrTV+qERt1gH5MJ5Ez7S5GIt+pLL4NGvKOvDR3JddGI4h6cL5en8TUJnM7HGxckG4fAw4IQsWHyQoPi3PCrgYDb60JmeWJZjoNZaotFuqHOwrCpoXZMFJPxXQjVya5T+cSVK6vATwoMUSMt3TZVYr4GXBLKpXbRHwvbx+GMDE2IjQ68wXH4GnGZG5Nd6nzkAsQsJbRv13+raMt1ZmD9nV3M9YIDOBmStXO5Y1IPRaFDrBbQqIbyu41x5mcanvMB/OWkA8NkHgp0tUPgaH1TgB0XPGvbtOzkGXAJIu0qY6ZBT3oDmf6W2u9KA4TJJBPohRcLKVdtwa6B+vbF8Qkn8PslY8F6x2Uo76HDGEvdzrf3EfOEwGh+K+GU2NPkF2zZ0QFk0N8YuQGH86XGlY1ubSJ8bNGSreEAniOqF/2HqoucK7YsCfy4eFUXyR5ZyqrElz8BjbycHLqIupA/FmZjGZdG1tvzR5hmpnLL8V+LNiuqDjHMxPGCT/SGWFjeuKn6BzGwKGXOaCS89mSzXSdElL/Ch/rnTJLNVxTeC3FChOkGRSkMiFIYCvqamGa6GaI4URMXhRH2JM+bfwhpFHQyPK1U5kgW7jFhGOvOv8SP3QzZ4B3fU3EYdAfMW6cTqL/K66bNMTGhwDn42VLuQiTlUyGRsqf/7zxy1jK4XFwGMuwhV/xr0bgDEftlWfrHC4i8/nIltsuckIJ6qMyDy7EwpR84WGRzLMXDHOKPj1PeRnEbl/p3jzffulxf1NB7JQoHUJynlePcw9XIG5oaYo8R4dn3NBkaEhIvSIddaJMMtZv+LfdBnDu/jRg5z/upL8JRIgzNY0LuHm4CgtbetRefWi6T+DXELJKL4NkFtty5mwXet6gL12H3e8S3rcOmc8T3nl47KU3sUsk1FCd4LRuRWrfpgz0ImDOXMS1fgYhf7K1WQbuWzwxnDi/c/i2o8mIV5z9Y89uJKka3qdzZKdct/4WvguNJEbyztDkc8v92mXYgGmJ/EITRzkzX9Yh6I/oUTuuRVExZPHsE4CbHA==
