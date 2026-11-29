# /code/local-deploy/stop.ps1
#
# Stops the controller and dashboard started by start.ps1, using the PID
# files it wrote (local-deploy/controller.pid, local-deploy/dashboard.pid).
# Safe to run even if one or both are not running: it reports that and moves
# on. Log files in local-deploy/logs/ are left in place.
#
# Parameters:
#   -ChallengeMode <on|off>  Accepted for symmetry with start.ps1 and always
#                             logged, but has no effect here: stopping does
#                             not change a running controller's guardrail
#                             state, it only terminates the processes. Pass
#                             the same value you started with if you track it
#                             in a wrapper script.

param(
    [string]$ChallengeMode
)

$LocalDeployDir = $PSScriptRoot

function Write-Step($msg) { Write-Host "[LOCAL] $msg" }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }

function Stop-ByPidFile($name, $pidFile) {
    if (-not (Test-Path $pidFile)) {
        Write-Step "$name is not running (no $pidFile)."
        return
    }
    $targetPid = Get-Content $pidFile -ErrorAction SilentlyContinue
    if (-not $targetPid) {
        Write-Warn "$name PID file $pidFile is empty; removing it."
        Remove-Item $pidFile -ErrorAction SilentlyContinue
        return
    }
    $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if (-not $proc) {
        Write-Step "$name (PID $targetPid) is already stopped; removing stale $pidFile."
        Remove-Item $pidFile -ErrorAction SilentlyContinue
        return
    }
    Write-Step "Stopping $name (PID $targetPid)..."
    Stop-Process -Id $targetPid -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
    if (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) {
        Write-Warn "$name (PID $targetPid) did not exit immediately; it may still be shutting down."
    } else {
        Write-Step "$name stopped."
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}

Stop-ByPidFile "Dashboard"  (Join-Path $LocalDeployDir "dashboard.pid")
Stop-ByPidFile "Controller" (Join-Path $LocalDeployDir "controller.pid")

if ($ChallengeMode) {
    $rawChallengeMode = $ChallengeMode.ToLower()
    if ($rawChallengeMode -ne "on" -and $rawChallengeMode -ne "off") {
        Write-Warn "Unknown -ChallengeMode '$ChallengeMode'; expected 'on' or 'off'. Ignoring."
    } else {
        Write-Step "Challenge mode was: $($rawChallengeMode.ToUpper()) (informational only; stopping does not change a running controller's guardrail state)"
    }
}

Write-Step "Done. Logs remain in $(Join-Path $LocalDeployDir 'logs')."
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=ccadcd0e8032a82129d287c6223a9a0a78b24d7ed8ded9c0aaf2744f7f5ecd5a4f9a43bd8dc6d21796fae0f97a2e860b5adf119f0815fc0b483725527eb0b2b5 sig=HYm8dCjdmPe4SBJYJGh311HUdekpRZ29Q7SeGSkxeTngbctLNwX/1xjBIojUpF7JgTcFFBshM9skd8SXjNH6incIBjaZBHUqdfjTT2EbJigc5YEi0gcDdx8EtTcGBwdJl/fig5YxHWUtvFK8X/q7mWrerN54FiBamALYYUZRCapLLbCheGB826wuFccwK0X8hHKJYcki02NBWyv/i8ML8vvDStwHGqicFTTioqZv34E1Zs/GZYccV1iOSz2/wmkpFOrz85CWdenyej2/N131inDMi240UjBY98r13lH8aqmGoKkW/eMFYUsCmyMhtQz01Czxzh2ZonDhUnYgHtKYKlEQADbAzM+F7IqBoWbD1rSOMyAvZU8gi2JMBnIKxRhWwCT8FnH1b9TyKtOOsMkVyuqm5omCq/nDY8M0NhzmMf+r2SaWZbIu5rauPae+3tw3ov4I1yzN6rp2SnFCIbZ/BcEWeClDG11pgcR8e85nPyTBhHzSVhUw11rX1x6HhYZe4s0wEVuA/luViykGal3bK2wm87mhN4LBMOGn2yjvfBwGD5SRBOP8UzRp6SEjyy43PKCEo+6rlGLG/ZlM9OfcJgod8FZW+GdiAiXI68JTiSB7EHJHAg7nBMpT8Oflya2F8j4wJOoClxOvn/IcDJl8a5ebtCrM8Bt6l+qYe9Mu3zhTjwt8JDvt6vQGBdOuyqP5ntsvInxHO9/uPuW/5MAG1b1ED12K48Z85xPE4X1d70LWH8Xy0DFk3Fx+yVBSReBuMwYcrMn/l53+xsQnJIJcOdc7VnsnDreLlxk1iw2bj52ELy2/lz1LQvhqya8FDsXj/GuZHtM4759hj8Ez1aoIxWKLdlbMOo4Z3XX/5is8xlPixOk/aWlTdSTG4Ec60yBXmJTC62xW4c4Ir/vpfYUgPHYLbFti8Oog/OV6ku8HO3KTt64RD4i5vKpzjGVtwU5iAGy3qvjvXF2ScW9MEoSSdKNFFBQG/7LiFJl+PwtTDY0XkCEdyBwaVRL6DkX2QGbCm5a9xH5ft05CmLgadibcyKU0tM3/FZR1R7NrsyUwKe/ynQojSaSRMMDIe8QpJVmRsnKwzi08Q6AwyMow4zHWwq9z4e904jBNvvVJFb1t/wPPUAdgxDjhCn1gK9VRUZew4zN4/8l3Jmmf0EiTuwcr4MIwb9rHfeTE59BM/k1PvFSHphHnlHwZgm13c4irdQlolB9Bpf7Kf/AaRzmkl2JOyk9iZLI55Vu7cGnW+UCiUorm2Luz6fXC8SaaDqBOn8HoTN1VNzOCtdB1jZWn1Qtmv7e3gFjmpVy6Or3d9KPm3rOnlgOrkNHsBBJs2xjzGYRISYR2+gW23Qm9JeKruhe8SA==
