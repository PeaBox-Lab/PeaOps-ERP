# PeaOps installer for Windows Server / Windows 10-11 VMs.
# Run elevated: powershell -ExecutionPolicy Bypass -File .\install.ps1
# Options: -SeedDemo  (creates demo company ACME + admin / Admin@123456 - change it!)
#          -SiteDomain erp.clientcorp.com
param(
  [switch]$SeedDemo,
  [string]$SiteDomain = "localhost",
  [string]$SuperAdminUsername = "superadmin",
  [string]$SuperAdminPassword = ""
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here
$envFile = Join-Path $here '.env.production'

Write-Host "==> Checking Docker Desktop"
$dockerCandidates = @(
  "$env:ProgramFiles\Docker\Docker\resources\bin\docker.exe",
  "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin\docker.exe"
)
$docker = $dockerCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and -not (Test-Path $docker)) {
  Write-Host "==> Installing Docker Desktop via winget"
  winget install -e --id Docker.DockerDesktop --accept-source-agreements --accept-package-agreements
  Write-Host "==> Launch Docker Desktop once to finish setup, then re-run this script."
  Start-Process "shell:AppsFolder\Docker.DockerForWindows.Settings"
  exit 0
}
$env:Path = "$env:ProgramFiles\Docker\Docker\resources\bin;$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin;$env:Path"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { $env:Path = "$env:LOCALAPPDATA\Programs\DockerDesktop\resources\bin;$env:Path" }

Write-Host "==> Generating .env.production (if missing)"
if (-not (Test-Path $envFile) -and (Test-Path (Join-Path $here '.env'))) {
  # Migrate installs created before .env.production became the canonical file.
  Copy-Item (Join-Path $here '.env') $envFile
  Write-Host "Migrated legacy .env to .env.production."
}
if (-not (Test-Path $envFile)) {
  # Hex strings contain no '=' padding or shell metacharacters.
  $pg = -join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })
  $sk = -join ((1..48) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })
  $generatedSuperPassword = -join ((1..18) | ForEach-Object { 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789!@#$%*'[(Get-Random -Max 61)] })
  if ([string]::IsNullOrWhiteSpace($SuperAdminPassword)) { $SuperAdminPassword = $generatedSuperPassword }
  @(
    "POSTGRES_DB=peaops",
    "POSTGRES_USER=peaops",
    "POSTGRES_PASSWORD=$pg",
    "PEAOPS_SECRET_KEY=$sk",
    "PEAOPS_ALLOWED_ORIGINS=https://$SiteDomain",
    "PEAOPS_ACCESS_TOKEN_MINUTES=15",
    "PEAOPS_SUPERADMIN_USERNAME=$SuperAdminUsername",
    "PEAOPS_SUPERADMIN_PASSWORD=$SuperAdminPassword"
  ) | Set-Content $envFile -Encoding UTF8
  Write-Host ".env.production created (secrets are git-ignored)."
  if ($generatedSuperPassword -and -not [string]::IsNullOrWhiteSpace($generatedSuperPassword)) {
    Write-Host "Generated SUPERADMIN credentials (shown once): $SuperAdminUsername / $SuperAdminPassword"
  }
}
else {
  $envText = Get-Content $envFile -Raw
  if ($envText -notmatch '(?m)^PEAOPS_SUPERADMIN_USERNAME=') { Add-Content $envFile "PEAOPS_SUPERADMIN_USERNAME=$SuperAdminUsername" }
  if ($envText -notmatch '(?m)^PEAOPS_SUPERADMIN_PASSWORD=') {
    $generatedSuperPassword = -join ((1..18) | ForEach-Object { 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789!@#$%*'[(Get-Random -Max 61)] })
    $superPass = if ([string]::IsNullOrWhiteSpace($SuperAdminPassword)) { $generatedSuperPassword } else { $SuperAdminPassword }
    Add-Content $envFile "PEAOPS_SUPERADMIN_PASSWORD=$superPass"
    if ($generatedSuperPassword) { Write-Host "Generated SUPERADMIN credentials (shown once): $SuperAdminUsername / $superPass" }
  }
}

Write-Host "==> Selecting proxy ports"
$envLines = Get-Content $envFile
$needHTTP = -not ($envLines -match '^HTTP_PORT=')
$needHTTPS = -not ($envLines -match '^HTTPS_PORT=')
if ($needHTTP -and $needHTTPS) {
  # Port 80 is usually taken by Windows/WSL on dev boxes; use 8080/8443 for the desktop launcher.
  Add-Content $envFile "HTTP_PORT=8080"
  Add-Content $envFile "HTTPS_PORT=8443"
}
$envLines = Get-Content $envFile
$httpPort = ($envLines -match '^HTTP_PORT=' | Select-Object -First 1) -replace '^HTTP_PORT=', ''
$httpsPort = ($envLines -match '^HTTPS_PORT=' | Select-Object -First 1) -replace '^HTTPS_PORT=', ''
Write-Host "Proxy ports: HTTP=$httpPort  HTTPS=$httpsPort"

Write-Host "==> Generating self-signed certs (if missing)"
if (-not (Test-Path certs\fullchain.pem)) {
  New-Item -ItemType Directory -Force certs | Out-Null
  python "$here\scripts\gen_self_signed_cert.py" $SiteDomain
  if ($LASTEXITCODE -ne 0) { throw "Failed to generate certs (need Python + cryptography installed)." }
  Write-Host "certs/ created (self-signed - replace with a real cert for production)."
}

Write-Host "==> Preflight"
$envContent = Get-Content $envFile -Raw
foreach ($name in @("POSTGRES_PASSWORD","PEAOPS_SECRET_KEY","PEAOPS_ALLOWED_ORIGINS")) {
  if ($envContent -notmatch "(?m)^$name=\S") { throw "$name is required in .env" }
}
if ($envContent -notmatch '(?m)^PEAOPS_SECRET_KEY=.{32,}') { throw "PEAOPS_SECRET_KEY must be at least 32 characters" }
if ($envContent -notmatch '(?m)^PEAOPS_ALLOWED_ORIGINS=https://') { throw "PEAOPS_ALLOWED_ORIGINS must start with https://" }
if (-not (Get-Command docker -ErrorAction SilentlyContinue) -and -not (Test-Path $docker)) { throw "docker CLI not found" }
foreach ($line in ($envContent -split "`r?`n")) {
  if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
    [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim('"'), 'Process')
  }
}
Write-Host "PeaOps server preflight passed."

Write-Host "==> Building and starting the stack"
docker compose --env-file .env.production -f docker-compose.production.yml build
docker compose --env-file .env.production -f docker-compose.production.yml up -d

if ($SeedDemo) {
  Write-Host "==> Seeding demo company + admin"
  docker compose --env-file .env.production -f docker-compose.production.yml cp scripts/seed_pilot_demo.py api:/tmp/seed_pilot_demo.py
  docker compose --env-file .env.production -f docker-compose.production.yml exec -T -e PYTHONPATH=/app -e PEAOPS_SUPERADMIN_USERNAME="$env:PEAOPS_SUPERADMIN_USERNAME" -e PEAOPS_SUPERADMIN_PASSWORD="$env:PEAOPS_SUPERADMIN_PASSWORD" api python /tmp/seed_pilot_demo.py
} else {
  Write-Host "==> Bootstrapping first company + superadmin"
  docker compose --env-file .env.production -f docker-compose.production.yml cp scripts/bootstrap_first_admin.py api:/tmp/bootstrap_first_admin.py
  docker compose --env-file .env.production -f docker-compose.production.yml exec -T -e PYTHONPATH=/app -e PEAOPS_SUPERADMIN_USERNAME="$env:PEAOPS_SUPERADMIN_USERNAME" -e PEAOPS_SUPERADMIN_PASSWORD="$env:PEAOPS_SUPERADMIN_PASSWORD" api python /tmp/bootstrap_first_admin.py
}

Write-Host ""
if ($SeedDemo) {
  Write-Host "PeaOps is up at http://${SiteDomain}:${httpPort}/ (HTTPS on ${httpsPort})  (demo seed: company 1 / admin / Admin@123456 - change it!)"
} else {
  Write-Host "PeaOps is up at http://${SiteDomain}:${httpPort}/ (HTTPS on ${httpsPort})  (first company + superadmin bootstrapped - change the superadmin password on first login)"
}
Write-Host "Verify: curl -k https://localhost:${httpsPort}/api/v1/health/ready"
Write-Host "Logs:   docker compose --env-file .env.production -f docker-compose.production.yml logs -f"