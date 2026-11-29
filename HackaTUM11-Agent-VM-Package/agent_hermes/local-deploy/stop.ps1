# /agent_hermes/local-deploy/stop.ps1
#
# Stops the Hermes agent started by start.ps1, using the PID file it wrote
# (local-deploy/agent.pid). Safe to run even if it is not running: it
# reports that and moves on. Log files in local-deploy/logs/ are left in
# place. (-Once runs leave no PID file, since they never backgrounded.)

$LocalDeployDir = $PSScriptRoot

function Write-Step($msg) { Write-Host "[HERMES] $msg" }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }

$AgentPidFile = Join-Path $LocalDeployDir "agent.pid"

if (-not (Test-Path $AgentPidFile)) {
    Write-Step "Hermes agent is not running (no $AgentPidFile)."
    exit 0
}
$targetPid = Get-Content $AgentPidFile -ErrorAction SilentlyContinue
if (-not $targetPid) {
    Write-Warn "Agent PID file $AgentPidFile is empty; removing it."
    Remove-Item $AgentPidFile -ErrorAction SilentlyContinue
    exit 0
}
$proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
if (-not $proc) {
    Write-Step "Hermes agent (PID $targetPid) is already stopped; removing stale $AgentPidFile."
    Remove-Item $AgentPidFile -ErrorAction SilentlyContinue
    exit 0
}
Write-Step "Stopping Hermes agent (PID $targetPid)..."
Stop-Process -Id $targetPid -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500
if (Get-Process -Id $targetPid -ErrorAction SilentlyContinue) {
    Write-Warn "Hermes agent (PID $targetPid) did not exit immediately; it may still be shutting down."
} else {
    Write-Step "Hermes agent stopped."
}
Remove-Item $AgentPidFile -ErrorAction SilentlyContinue

Write-Step "Done. Logs remain in $(Join-Path $LocalDeployDir 'logs')."
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=049e31e1811698b7aee462d3b2e7ce505254e8e3dd81697e928177f0490d04f820f4be6dd06e67a8801f76be8e074ca5b0c023c9d37e107946d98460610e0096 sig=Uf8R4cFm86IMGsgiDauTRi6Fud8VRHq+bPEyygbPS5zxiDCujcUMz1/RnEjlUAD8z9y2rCMJGysp/fAN1VhcadRlEmQLblr0DOf9w6NnJWaoBYyaohzML3QYBiur/csaFKcf//zF8i0zM3tnZ4yco6uva02JNVJwbiKRBIPX1sKMUNbIjHTC0dFcAimkcSGarAzL/kwf94c8jFe0/DIbqQy0hoUtBRiQog2n+3VUsqh8mYg1jZr/zdHcXvKPoFNVfzvW8UARv16uir/wqBSHHqGkktvYfWfkGrSyRCg3nnuVNLI7lC8DVkmYnnATOIdDQbEfXbStbRhqSUa8B2eEzxUX7eK08fUQgkkPnnIOI/QfG5avIbEwdoc/5bpM522uM0RZCsVtEwxR+eK5Yjz7PENHYo+kHc+gNEz070fmAomCskvtyJ0jitxFBQxwg0kDCQdZtDALEPEMVrsqCOpnfafSrHPfaQHcf82uP8IQmCaFypXERZqfZUvbyeREuB0bk5EFLMNUOk/TUK429ssfw5NLGTDK+efBGfOTYLtAIiDXOYS5HhTCkUqtN/7F7xs7U+B6ypqYdWrcylQb8NnaRf4ijjIgQoW+GR0Y2DjpSNRy7YRZ43eU4omrONEODk91bmVfmUoMD05aM67kHQpBmUSCFA6ZzSfiyye0EgRP3GqlSGGPs3O70Xha9G8XNIZFtcnAVdsI7GiCuV15jQ8hp+/M67kbTuMG0jhS+aV4BdyOo97dt3ZwvFBKzaQj1U8UAit/LeoWeTW88KL8s4d5J6OxnsHbu0P5tHaJV/qMj6aAXd8246wWkbiZAinIN6e+GroZa72bbju5PETecmLRV3U3niu2jUKepACyfWS5TBlExS9fK//YKgR9S59F3RnBXSi9w+Mol+XUlhcFHWw/xTbizLyDyX84k5vR6g6VYTaYdndgjTETFAwBGHlsBKaFcQPb8tvTVfKFMGxDmlVOj1/2HnK19vStnehbHbwDvZaGwRuCH75x21ti95tIAZFh4q+AN7S4V17Xw3njeWVzkaIzD3C8jGoxJ5BaKKBKth5MewJZUPSv4X6IO5H7JvPJOpRSjjCSctemlLsyvIABYa+zKdydRwF5kSUhBXQWJA0mDgk+Pox4boH8cLGSTLtaRfjXHrpSq9iTr7fPwtUsNIXTV0yof3fG2aCJ062ofyvp0rZC80HrdP3vgNeQYT6XdWjCAdnZ+XNJGhTvH5dDP+kfs+0YqHVA4GXP/QSb3Bh30uyzCW4CQE2D4wYGnuwzZUg8T7FMG2UEu8XyKhc3RGsECA8oQgv0hozmG8VlJ5Kpk1EMlPyvZY0PWij1tVh2q3OQGsHjicGUJSdVCKyv1A==
