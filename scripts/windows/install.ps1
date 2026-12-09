#Requires -Version 5.1
<#
.SYNOPSIS
  One-time Finwoven setup for a Windows 10/11 device (run PowerShell as Administrator).

.DESCRIPTION
  Installs the agreed pinned tools from their official sources, then configures PostgreSQL and
  Neo4j as Windows services bound to 127.0.0.1. Safe to re-run: every step checks first.

    uv 0.13.13          astral.sh versioned installer
    Python 3.14         installed by uv
    Node.js 26.14.0     nodejs.org MSI, SHA-256 checked against SHASUMS256.txt
    Temurin 21 JRE      winget EclipseAdoptium.Temurin.21.JRE
    PostgreSQL 18.7     EDB Windows installer (unattended), service postgresql-x64-18
    Neo4j 2026.10.2     dist.neo4j.org Community zip, SHA-256 checked, Windows service under a
                        dedicated local account (not LocalSystem)

  Switches let CI skip tools it installs another way.
#>
[CmdletBinding()]
param(
    [string]$ToolsDir = 'C:\finwoven-tools',
    [switch]$SkipUv,
    [switch]$SkipNode,
    [switch]$SkipJava,
    [switch]$SkipPostgres,
    [switch]$SkipNeo4j
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest

$UvVersion = '0.13.13'
$PythonVersion = '3.14'
$NodeVersion = '26.14.0'
$PgVersion = '18.7'
$PgInstaller = 'postgresql-18.7-1-windows-x64.exe'
$PgService = 'postgresql-x64-18'
$Neo4jVersion = '2026.10.2'
$Neo4jServiceAccount = 'finwoven-neo4j'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$DevPy = Join-Path $RepoRoot 'scripts\dev.py'

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

function Assert-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script from an elevated PowerShell (Run as Administrator).'
    }
}

function Update-SessionPath {
    # Add PATH entries that installers just wrote to the registry, keeping everything already
    # on this session's PATH (tools set up only for this session must not disappear).
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $seen = @{}
    $merged = foreach ($entry in (@($env:Path, $machine, $user, "$env:USERPROFILE\.local\bin") -join ';') -split ';') {
        $trimmed = $entry.Trim()
        if ($trimmed -and -not $seen.ContainsKey($trimmed.ToLowerInvariant())) {
            $seen[$trimmed.ToLowerInvariant()] = $true
            $trimmed
        }
    }
    $env:Path = $merged -join ';'
}

function Get-File([string]$Url, [string]$OutFile) {
    if (-not (Test-Path $OutFile)) {
        Write-Host "    downloading $Url"
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
    }
}

function Assert-Sha256([string]$File, [string]$Expected) {
    $actual = (Get-FileHash -Algorithm SHA256 -Path $File).Hash.ToLowerInvariant()
    if ($actual -ne $Expected.ToLowerInvariant()) {
        Remove-Item $File -Force
        throw "SHA-256 mismatch for $File (expected $Expected, got $actual)"
    }
}

function Invoke-Dev([string[]]$DevArgs) {
    & uv run --project (Join-Path $RepoRoot 'backend') --no-sync python $DevPy @DevArgs
    if ($LASTEXITCODE -ne 0) { throw "dev.py $($DevArgs -join ' ') failed ($LASTEXITCODE)" }
}

function Get-EnvValue([string]$Key) {
    $value = & uv run --project (Join-Path $RepoRoot 'backend') --no-sync python $DevPy get-env $Key
    if ($LASTEXITCODE -ne 0) { return $null }
    return ($value | Select-Object -Last 1).Trim()
}

function Grant-ServiceLogonRight([string]$Account) {
    $sid = (New-Object Security.Principal.NTAccount($Account)).Translate([Security.Principal.SecurityIdentifier]).Value
    $tmp = Join-Path $env:TEMP 'finwoven-secpol'
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $cfg = Join-Path $tmp 'export.inf'
    secedit /export /cfg $cfg /areas USER_RIGHTS | Out-Null
    $lines = Get-Content $cfg
    $line = $lines | Where-Object { $_ -like 'SeServiceLogonRight*' }
    if ($line -and $line -match [regex]::Escape("*$sid")) { return }
    if ($line) {
        $lines = $lines -replace '^SeServiceLogonRight\s*=\s*(.*)$', "SeServiceLogonRight = `$1,*$sid"
    } else {
        $lines = $lines -replace '^\[Privilege Rights\]$', "[Privilege Rights]`r`nSeServiceLogonRight = *$sid"
    }
    $import = Join-Path $tmp 'import.inf'
    Set-Content -Path $import -Value $lines -Encoding Unicode
    secedit /configure /db (Join-Path $tmp 'secedit.sdb') /cfg $import /areas USER_RIGHTS | Out-Null
    Remove-Item $tmp -Recurse -Force
}

function Grant-ServiceControlToCurrentUser([string]$ServiceName) {
    # Lets the installing user start/stop/query this one service without elevation (RP WP DT LO).
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $sddl = ((& sc.exe sdshow $ServiceName) | Where-Object { $_ -match '^D:' } | Select-Object -First 1).Trim()
    if (-not $sddl) { throw "could not read the security descriptor of $ServiceName" }
    $ace = "(A;;RPWPDTLOCRRC;;;$sid)"
    if ($sddl.Contains($ace)) { return }
    $idx = $sddl.IndexOf('S:')
    if ($idx -ge 0) { $new = $sddl.Substring(0, $idx) + $ace + $sddl.Substring($idx) } else { $new = $sddl + $ace }
    & sc.exe sdset $ServiceName $new | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not grant service control on $ServiceName" }
}

Assert-Admin
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
$Downloads = Join-Path $ToolsDir 'downloads'
New-Item -ItemType Directory -Force -Path $Downloads | Out-Null

# ------------------------------------------------------------------ uv + Python
if (-not $SkipUv) {
    Write-Step "uv $UvVersion"
    Update-SessionPath
    $current = (Get-Command uv -ErrorAction SilentlyContinue) | ForEach-Object { (& uv --version) -replace '^uv\s+(\S+).*$', '$1' }
    if ($current -ne $UvVersion) {
        powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/$UvVersion/install.ps1 | iex"
        Update-SessionPath
    }
    Write-Step "Python $PythonVersion (managed by uv)"
    & uv python install $PythonVersion
    if ($LASTEXITCODE -ne 0) { throw 'uv python install failed' }
}
Update-SessionPath
& uv sync --locked --project (Join-Path $RepoRoot 'backend')
if ($LASTEXITCODE -ne 0) { throw 'uv sync failed' }

Write-Step '.env (per-device secrets)'
Invoke-Dev @('init-secrets')

# ------------------------------------------------------------------ Node.js
if (-not $SkipNode) {
    Write-Step "Node.js $NodeVersion"
    $nodeOk = $false
    if (Get-Command node -ErrorAction SilentlyContinue) { $nodeOk = ((& node --version) -eq "v$NodeVersion") }
    if (-not $nodeOk) {
        $msi = Join-Path $Downloads "node-v$NodeVersion-x64.msi"
        $sums = Join-Path $Downloads "node-v$NodeVersion-SHASUMS256.txt"
        Get-File "https://nodejs.org/dist/v$NodeVersion/SHASUMS256.txt" $sums
        Get-File "https://nodejs.org/dist/v$NodeVersion/node-v$NodeVersion-x64.msi" $msi
        $expected = ((Get-Content $sums | Where-Object { $_ -match "node-v$NodeVersion-x64\.msi$" }) -split '\s+')[0]
        Assert-Sha256 $msi $expected
        Start-Process msiexec.exe -Wait -ArgumentList @('/i', "`"$msi`"", '/qn', '/norestart')
        Update-SessionPath
    }
}

# ------------------------------------------------------------------ Java 21
if (-not $SkipJava) {
    Write-Step 'Temurin 21 JRE'
    $javaOk = $false
    if (Get-Command java -ErrorAction SilentlyContinue) {
        $javaOut = (& cmd /c 'java -version 2>&1') -join ' '
        $javaOk = $javaOut -match 'version "21'
    }
    if (-not $javaOk) {
        winget install --exact --id EclipseAdoptium.Temurin.21.JRE --silent --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -ne 0) { throw 'winget install of Temurin 21 failed' }
        Update-SessionPath
    }
}

# Neo4j 2026.x needs Java 21. Devices (and CI runners) often have several JDKs and
# JAVA_HOME may point at another one, so resolve a Java 21 home explicitly.
function Get-Java21Home {
    $roots = @("$env:ProgramFiles\Eclipse Adoptium", "$env:ProgramFiles\Java", "$env:ProgramFiles\Microsoft")
    foreach ($root in $roots) {
        if (-not (Test-Path $root)) { continue }
        $hit = Get-ChildItem -Path $root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^(jre|jdk)-?21[.\-]' -and (Test-Path (Join-Path $_.FullName 'bin\java.exe')) } |
            Sort-Object Name -Descending | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    foreach ($candidate in @($env:JAVA_HOME)) {
        if ($candidate -and (Test-Path (Join-Path $candidate 'bin\java.exe'))) {
            $out = (& cmd /c "`"$(Join-Path $candidate 'bin\java.exe')`" -version 2>&1") -join ' '
            if ($out -match 'version "21') { return $candidate }
        }
    }
    throw 'Java 21 not found. Install Temurin 21 (run without -SkipJava) or set JAVA_HOME to a Java 21 install.'
}

# ------------------------------------------------------------------ PostgreSQL 18.7
if (-not $SkipPostgres) {
    Write-Step "PostgreSQL $PgVersion (service $PgService)"
    $pgPrefix = 'C:\Program Files\PostgreSQL\18'
    $pgData = Join-Path $pgPrefix 'data'
    if (-not (Get-Service $PgService -ErrorAction SilentlyContinue)) {
        $exe = Join-Path $Downloads $PgInstaller
        Get-File "https://get.enterprisedb.com/postgresql/$PgInstaller" $exe
        $superPassword = Get-EnvValue 'FINWOVEN_PG_SUPERUSER_PASSWORD'
        $port = Get-EnvValue 'FINWOVEN_PG_PORT'
        $pgArgs = @(
            '--mode', 'unattended', '--unattendedmodeui', 'none',
            '--superpassword', $superPassword, '--serverport', $port,
            '--servicename', $PgService, '--prefix', "`"$pgPrefix`"", '--datadir', "`"$pgData`"",
            '--enable-components', 'server,commandlinetools', '--disable-components', 'pgAdmin,stackbuilder'
        )
        $proc = Start-Process -FilePath $exe -ArgumentList $pgArgs -Wait -PassThru
        if ($proc.ExitCode -ne 0) { throw "PostgreSQL installer failed ($($proc.ExitCode))" }
    } else {
        Write-Host '    service already installed; keeping your existing superuser password in .env'
    }
    Invoke-Dev @('set-env', 'FINWOVEN_PG_BIN', (Join-Path $pgPrefix 'bin'))
    Invoke-Dev @('set-env', 'FINWOVEN_PG_CONF', (Join-Path $pgData 'postgresql.conf'))
    Invoke-Dev @('configure-services', '--pg-conf', (Join-Path $pgData 'postgresql.conf'))
    Set-Service -Name $PgService -StartupType Manual
    Grant-ServiceControlToCurrentUser $PgService
    Restart-Service -Name $PgService
}

# ------------------------------------------------------------------ Neo4j Community
if (-not $SkipNeo4j) {
    Write-Step "Neo4j Community $Neo4jVersion (Windows service)"
    $neo4jHome = Join-Path $ToolsDir "neo4j-community-$Neo4jVersion"
    if (-not (Test-Path (Join-Path $neo4jHome 'bin\neo4j.bat'))) {
        $zip = Join-Path $Downloads "neo4j-community-$Neo4jVersion-windows.zip"
        $sha = "$zip.sha256"
        Get-File "https://dist.neo4j.org/neo4j-community-$Neo4jVersion-windows.zip" $zip
        Get-File "https://dist.neo4j.org/neo4j-community-$Neo4jVersion-windows.zip.sha256" $sha
        Assert-Sha256 $zip ((Get-Content $sha -Raw).Trim() -split '\s+')[0]
        Expand-Archive -Path $zip -DestinationPath $ToolsDir -Force
    }
    $neo4jConf = Join-Path $neo4jHome 'conf\neo4j.conf'
    Invoke-Dev @('set-env', 'FINWOVEN_NEO4J_HOME', $neo4jHome)
    Invoke-Dev @('set-env', 'FINWOVEN_NEO4J_CONF', $neo4jConf)
    Invoke-Dev @('configure-services', '--neo4j-conf', $neo4jConf)

    $env:JAVA_HOME = Get-Java21Home
    Write-Host "    using Java 21 at $env:JAVA_HOME"
    Invoke-Dev @('set-env', 'FINWOVEN_JAVA_HOME', $env:JAVA_HOME)
    $neo4jBat = Join-Path $neo4jHome 'bin\neo4j.bat'
    $adminBat = Join-Path $neo4jHome 'bin\neo4j-admin.bat'
    $authFile = Join-Path $neo4jHome 'data\dbms\auth.ini'
    if (-not (Test-Path $authFile)) {
        $neoPassword = Get-EnvValue 'FINWOVEN_NEO4J_PASSWORD'
        & $adminBat dbms set-initial-password $neoPassword
        if ($LASTEXITCODE -ne 0) { throw 'neo4j-admin set-initial-password failed' }
    }

    # Dedicated local account for the service (ADR-015): not LocalSystem.
    $accountPassword = $null
    if (-not (Get-LocalUser -Name $Neo4jServiceAccount -ErrorAction SilentlyContinue)) {
        $bytes = New-Object byte[] 32
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $accountPassword = [Convert]::ToBase64String($bytes) + 'aA1!'
        $secure = ConvertTo-SecureString $accountPassword -AsPlainText -Force
        New-LocalUser -Name $Neo4jServiceAccount -Password $secure -PasswordNeverExpires -UserMayNotChangePassword `
            -Description 'Runs the local Finwoven Neo4j service' | Out-Null
    }
    Grant-ServiceLogonRight $Neo4jServiceAccount
    foreach ($sub in @('data', 'logs', 'run', 'import', 'plugins', 'conf', 'licenses')) {
        $dir = Join-Path $neo4jHome $sub
        if (Test-Path $dir) { icacls $dir /grant "${Neo4jServiceAccount}:(OI)(CI)M" /T /Q | Out-Null }
    }
    icacls $neo4jHome /grant "${Neo4jServiceAccount}:(OI)(CI)RX" /T /Q | Out-Null

    $env:NEO4J_HOME = $neo4jHome
    if (-not (Get-Service -Name 'neo4j' -ErrorAction SilentlyContinue)) {
        & $neo4jBat windows-service install
        if ($LASTEXITCODE -ne 0) { throw 'neo4j windows-service install failed' }
    }
    if ($accountPassword) {
        & sc.exe config neo4j obj= ".\$Neo4jServiceAccount" password= $accountPassword | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'could not set the Neo4j service account' }
        $accountPassword = $null
    }
    Set-Service -Name 'neo4j' -StartupType Manual
    Grant-ServiceControlToCurrentUser 'neo4j'
    Restart-Service -Name 'neo4j'
}

Write-Step 'Done. Next: scripts\windows\start-services.ps1, then dev.py doctor --require-services'
