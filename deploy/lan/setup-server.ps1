<#
 LAN server PC setup for Windows 10/11 (run in an elevated PowerShell).
 UNTESTED ON WINDOWS: written against the bash reference deploy/lan/setup-server.sh, which is
 tested on real PostgreSQL 16. Review the output before trusting a pharmacy to it.

 What it does:
   1. Checks PostgreSQL 16 (installs with winget if missing; contrib/pg_trgm ships with it).
   2. Creates role+db "pharmacore" with a generated password; enables pg_trgm.
   3. Writes C:\ProgramData\PharmaCore\server.env readable by Administrators and SYSTEM only.
   4. Opens TCP 8000 on the Private profile, LocalSubnet only.
   5. Registers a Scheduled Task (SYSTEM, at startup, restart on failure) that runs the engine
      with WEB_CONCURRENCY workers.
 Usage:  .\setup-server.ps1 -EnginePath "C:\Program Files\PharmaCore\resources\engine\pharmacore-engine.exe"
#>
param(
  [Parameter(Mandatory = $true)][string]$EnginePath,
  [int]$Workers = 4,
  [int]$PgPort = 5432
)
$ErrorActionPreference = 'Stop'
$Data = Join-Path $env:ProgramData 'PharmaCore'
$EnvFile = Join-Path $Data 'server.env'

function New-Secret([int]$bytes) {
  $b = New-Object byte[] $bytes
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  return ([Convert]::ToBase64String($b)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

# 1. PostgreSQL 16
$pgBin = Get-ChildItem 'C:\Program Files\PostgreSQL\16\bin\psql.exe' -ErrorAction SilentlyContinue
if (-not $pgBin) {
  $superPass = New-Secret 18
  winget install --id PostgreSQL.PostgreSQL.16 --silent --accept-package-agreements --accept-source-agreements `
    --override "--mode unattended --superpassword $superPass --serverport $PgPort"
  $pgBin = Get-Item 'C:\Program Files\PostgreSQL\16\bin\psql.exe'
  New-Item -ItemType Directory -Force $Data | Out-Null
  Set-Content -Path (Join-Path $Data 'pg-superuser.txt') -Value $superPass
  icacls (Join-Path $Data 'pg-superuser.txt') /inheritance:r /grant:r 'Administrators:F' 'SYSTEM:F' | Out-Null
} else {
  $superPass = Read-Host 'PostgreSQL superuser (postgres) password' -AsSecureString
  $superPass = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($superPass))
}
$psql = $pgBin.FullName
$env:PGPASSWORD = $superPass

# PostgreSQL listens on loopback only: terminals talk to the API on 8000, never to the database.
$conf = 'C:\Program Files\PostgreSQL\16\data\postgresql.conf'
if (-not (Select-String -Path $conf -Pattern "^listen_addresses\s*=\s*'127.0.0.1'" -Quiet)) {
  Add-Content $conf "`nlisten_addresses = '127.0.0.1'"
  Restart-Service -Name 'postgresql-x64-16'
}

# 2. role, database, extension
New-Item -ItemType Directory -Force $Data | Out-Null
if (Test-Path $EnvFile) {
  $dbPass = ((Select-String -Path $EnvFile -Pattern '^DATABASE_URL=postgresql://pharmacore:([^@]*)@').Matches[0].Groups[1].Value)
  $secret = ((Select-String -Path $EnvFile -Pattern '^PHARMACORE_SECRET_KEY=(.*)$').Matches[0].Groups[1].Value)
} else {
  $dbPass = New-Secret 24
  $secret = New-Secret 48
}
$roleSql = "DO `$`$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='pharmacore') THEN CREATE ROLE pharmacore LOGIN; END IF; END `$`$; ALTER ROLE pharmacore PASSWORD '$dbPass';"
$roleSql | & $psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $PgPort -U postgres -d postgres -q
$exists = & $psql -h 127.0.0.1 -p $PgPort -U postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='pharmacore'"
if ($exists -ne '1') { & $psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $PgPort -U postgres -d postgres -c "CREATE DATABASE pharmacore OWNER pharmacore ENCODING 'UTF8'" }
& $psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -p $PgPort -U postgres -d pharmacore -c 'CREATE EXTENSION IF NOT EXISTS pg_trgm'
Remove-Item Env:PGPASSWORD

# 3. env file (ACL: Administrators + SYSTEM only)
@"
DATABASE_URL=postgresql://pharmacore:$dbPass@127.0.0.1:$PgPort/pharmacore
PHARMACORE_SECRET_KEY=$secret
PHARMACORE_DEMO_DATA=0
PHARMACORE_TZ=Africa/Cairo
WEB_CONCURRENCY=$Workers
"@ | Set-Content -Path $EnvFile -Encoding ascii
icacls $EnvFile /inheritance:r /grant:r 'Administrators:F' 'SYSTEM:F' | Out-Null

# 4. firewall: Private profile + local subnet only
Get-NetFirewallRule -DisplayName 'PharmaCore API 8000' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName 'PharmaCore API 8000' -Direction Inbound -Protocol TCP -LocalPort 8000 `
  -Action Allow -Profile Private -RemoteAddress LocalSubnet | Out-Null

# 5. scheduled task: loads server.env, runs the engine, restarts on failure
$runner = Join-Path $Data 'run-server.ps1'
@"
Get-Content '$EnvFile' | ForEach-Object { if (`$_ -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable(`$Matches[1], `$Matches[2], 'Process') } }
& '$EnginePath' --host 0.0.0.0 --port 8000 --workers $Workers
"@ | Set-Content -Path $runner -Encoding ascii
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$runner`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
Register-ScheduledTask -TaskName 'PharmaCore Server' -Action $action -Trigger $trigger -Settings $settings `
  -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName 'PharmaCore Server'
Write-Host "Done. Check http://localhost:8000/api/health, then connect terminals to this PC's static LAN IP."
