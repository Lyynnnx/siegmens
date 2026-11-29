# /code/docker-deploy/deploy.ps1

Write-Host "[DEPLOY] Checking team_id.txt..."

$teamFile = "team_id.txt"

if (!(Test-Path $teamFile)) {
    Write-Host "[ERROR] team_id.txt missing. Please create it with a valid team ID (1–254)." -ForegroundColor Red
    exit 1
}

$TEAM_ID = Get-Content $teamFile | ForEach-Object { $_.Trim() }

if (-not ($TEAM_ID -match '^\d+$')) {
    Write-Host "[ERROR] team_id.txt must contain a number." -ForegroundColor Red
    exit 1
}

if ([int]$TEAM_ID -le 0 -or [int]$TEAM_ID -ge 255) {
    Write-Host "[ERROR] team-id must be between 1 and 254." -ForegroundColor Red
    exit 1
}

Write-Host "[INFO] Using TEAM_ID = $TEAM_ID"

$REALISM_PROFILE = if ($env:SIMULATION_REALISM_PROFILE) { $env:SIMULATION_REALISM_PROFILE.Trim().ToLower() } else { "realistic" }
if ($REALISM_PROFILE -notin @("conservative", "realistic", "harsh")) {
    Write-Host "[WARN] Invalid SIMULATION_REALISM_PROFILE '$REALISM_PROFILE'. Using 'realistic'." -ForegroundColor Yellow
    $REALISM_PROFILE = "realistic"
}

Write-Host "[INFO] Using SIMULATION_REALISM_PROFILE = $REALISM_PROFILE"
$env:SIMULATION_REALISM_PROFILE = $REALISM_PROFILE

Write-Host "[DEPLOY] Checking AUTH_TOKEN..."
python ensure_env.py

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] ensure_env.py failed." -ForegroundColor Red
    exit 1
}

Write-Host "[DEPLOY] Generating docker-compose.yml..."
python autocompose.py

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] autocompose.py failed." -ForegroundColor Red
    exit 1
}

Write-Host "[DEPLOY] Building all containers..."
docker-compose build

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] docker-compose build failed." -ForegroundColor Red
    exit 1
}

Write-Host "[DEPLOY] Starting all containers..."
docker-compose up -d

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] docker-compose up failed." -ForegroundColor Red
    exit 1
}

Write-Host "[DEPLOY] Deployment complete." -ForegroundColor Green
Write-Host "[DEPLOY] Controller: http://127.$TEAM_ID.254.1:6000"
Write-Host "[DEPLOY] Dashboard:  http://127.$TEAM_ID.254.2:8000"
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=e9c1bd34768ac92d3655b11ad01008330298615c09e452bfbb822d031e7eb6f9779528b817a15348ff1b76d95f823956d8cef0182d13edd49550afaa0468b23d sig=mZdNGsJXVfPlG0ariX1FfcBGV2sATeeaA/BF8bHxVJwUpOnq+Q0ND2GfXiSONDYYBXI9sBMPBLto16swu7iRaKhNgOE38z5DRPnvAAkOwRFPUmZmoTVTdMhXe2khmdsqJTCDY7XhkXoqgOdkPhu4GqkWGDm1sXjVtxDcxVQnBw5x0IH3yIF9eGx9+aJFlZ5kC35f3OVBj0GR//jSd6ZzNZa2HUDNoOD++25EUBGQC1+NurdnYjMR3BOxtTHKMlUxIjdeX0GmUOTFi3Qz+tHIrPObp3jDlPQ/k/CmBMEPJW7ZpyIwhLtbELRHo6FWpokoxEBuqTQZkt3u8/ZCjJ1wEMJmI4p9AXaId8iCm5C8qLXhtFsSLIrxru50sIQ2Oza3FpYBX1b9CwnTh2hm3Fy8e42/jdu5OyJ/VWqEaB2pW8seFS3rIUd9f16iHAAYtxt0Z6mPLVXe7caoAd2Su4nLkEHr2/5jKQ0icp3hid1mMBhiCdEE/Nb+BdzqEgMI9/xUClFt4Y+PpR8iazEZlfwQ1HKmhrSAo4WMexjJu4OFnDhw6w9w/fpBJbBLd07iWmeipTzZkOPWc0nVAZujO7nDOCLGL+K2CDxCpRfi4QAlqOhv3+IAy/kkOvoApMwQhYC+TDG+QoJrkNgltMBh7FHwNVbxegdtB5TtgcHhcmAxQp4t0yY8rHFtyCpV5IoDQDMAB5JkvV8mzs+UqKriP5rWKIHlcfcxTha2l1b9uz8MVVnfyGADKXs2yYwQRddY2uoems6fVDWbW1lhJo231a9yAv4HlQwWtKBG4ua8TaD8a1m/XztcRbftUyWalcWhWBc8MV1myptonS2k/IOxX+sDBzxf70iTJLl4CZTsBURQU0tcGE5G+c6JlICO6b7XWrBW16yiWdXkpv7JtLRbvG3BP2A9pGF8QUz9HwI65w7UX8PWu27F1tPfmbu2jCatrRg9v4AbfnbdAwYJdU/p64T39BJymfXqstcPzC6AAqrlkjQMSYvaLrQTWbwYzXa0ilBIiUhcLpJqcG+s3czM4kk1R+11NNLXVQDV4tvI4zgVko9S0u4Jpf+oq/y/6j3Qg1CAZQcJlFez/Fe1gkq3YrQv73H5yxCGOMsAYu8Nnj59fmbxLF7oe7+K4UFoqC17uieVMFHCcFsoEkQ7/FcIyHV9RvAnezwTU5qo9O3ruEzyHYKTB9uGNg3Ub3A1aFRSAupG6H+y7Kh+hY5RdLlGYMCh662Lo1B/xfaMRQM4jTO7EXT/7u1jnhhISIulrImUf3U0jpZvepIb+5bxAQ2NSv2IJMRXQ617wu6LLlMLHGY7YqiSsPmSCdPaOAFGFrw+Pe9MZPBGzMIBZIGbqgleaD4wXQ==
