#Requires -Version 5.1
<#
.SYNOPSIS
  One-time Finwoven setup for a Windows 10/11 device WITHOUT administrator rights.

.DESCRIPTION
  For devices where you cannot run PowerShell as Administrator (for example a work laptop).
  Everything goes under your user profile (default %LOCALAPPDATA%\finwoven-tools) and runs as
  your own processes bound to 127.0.0.1. Nothing is installed as a Windows service, nothing is
  written to Program Files or the machine registry, and no MSI, winget or UAC prompt is used.

    uv 0.13.13          astral.sh per-user installer (%USERPROFILE%\.local\bin)
    Python 3.14         installed by uv
    Node.js 26.14.0     nodejs.org zip, SHA-256 checked against SHASUMS256.txt, added to your
                        user PATH
    Java 21 (Temurin)   Adoptium JRE zip, SHA-256 checked against the Adoptium API; the exact
                        release is printed and recorded (use -JavaRelease to pin one)
    PostgreSQL 18.7     EDB binaries zip (no installer); cluster created with initdb under your
                        profile, scram-sha-256, listening on 127.0.0.1 only
    Neo4j 2026.10.2     dist.neo4j.org Community zip, SHA-256 checked, run in console mode

  Afterwards use scripts\windows\start-services.ps1 / stop-services.ps1 / status.ps1 as usual:
  they see FINWOVEN_SERVICE_MODE=user in .env and start or stop these processes instead of
  services. The processes stop when you sign out or restart; run start-services.ps1 again.

  Work-laptop limits this script cannot change: a device policy (AppLocker, WDAC) that blocks
  programs in your profile, or a proxy that blocks the download sites. Both produce a message
  saying which step and which site or folder; ask IT to allow it, or use another device.
#>
[CmdletBinding()]
param(
    [string]$ToolsDir = (Join-Path $env:LOCALAPPDATA 'finwoven-tools'),
    [string]$JavaRelease = '',
    [switch]$SkipUv,
    [switch]$SkipNode,
    [switch]$SkipJava,
    [switch]$SkipPostgres,
    [switch]$SkipNeo4j,
    [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'user-services.ps1')

$UvVersion = '0.13.13'
$PythonVersion = '3.14'
$NodeVersion = '26.14.0'
$PgVersion = '18.7'
$PgZip = 'postgresql-18.7-1-windows-x64-binaries.zip'
$Neo4jVersion = '2026.10.2'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$DevPy = Join-Path $RepoRoot 'scripts\dev.py'

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

# Corporate networks: use the system proxy with the signed-in user's credentials, and TLS 1.2
# (Windows PowerShell 5.1 may default to older protocols).
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
if ([System.Net.WebRequest]::DefaultWebProxy) {
    [System.Net.WebRequest]::DefaultWebProxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
}

# Many work networks inspect HTTPS and re-sign it with a company root certificate that only the
# Windows certificate store knows. uv and Node.js ship their own certificate lists, so tell them
# to use the Windows store (harmless elsewhere: it also holds the public roots). Saved for your
# user so later uv and npm commands in new terminals work too.
foreach ($pair in @(@('UV_SYSTEM_CERTS', 'true'), @('NODE_USE_SYSTEM_CA', '1'))) {
    Set-Item -Path "Env:$($pair[0])" -Value $pair[1]
    if ([Environment]::GetEnvironmentVariable($pair[0], 'User') -ne $pair[1]) {
        [Environment]::SetEnvironmentVariable($pair[0], $pair[1], 'User')
        Write-Host "    set $($pair[0])=$($pair[1]) for your user (use the Windows certificate store)"
    }
}

function Get-File([string]$Url, [string]$OutFile) {
    if (Test-Path $OutFile) { return }
    Write-Host "    downloading $Url"
    $partial = "$OutFile.partial"
    try {
        Invoke-WebRequest -Uri $Url -OutFile $partial -UseBasicParsing -UseDefaultCredentials
    } catch {
        Remove-Item $partial -Force -ErrorAction SilentlyContinue
        $host_ = ([Uri]$Url).Host
        throw "Download failed from $host_ ($($_.Exception.Message)). If your network uses a proxy or blocks this site, ask IT to allow $host_, or download $Url yourself and save it as $OutFile, then re-run."
    }
    Move-Item $partial $OutFile -Force
}

function Get-Json([string]$Url) {
    try {
        return Invoke-RestMethod -Uri $Url -UseBasicParsing -UseDefaultCredentials
    } catch {
        throw "Could not reach $(([Uri]$Url).Host) ($($_.Exception.Message)). Ask IT to allow it, or install Java 21 yourself and re-run with -SkipJava after setting JAVA_HOME."
    }
}

function Assert-Sha256([string]$File, [string]$Expected) {
    # .NET directly rather than Get-FileHash, which is missing when Windows PowerShell 5.1 is
    # started from PowerShell 7 (VS Code's default terminal) with PowerShell 7's module path.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($File)
    try { $bytes = $sha.ComputeHash($stream) } finally { $stream.Dispose(); $sha.Dispose() }
    $actual = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    if ($actual -ne $Expected.ToLowerInvariant()) {
        Remove-Item $File -Force
        throw "SHA-256 mismatch for $File (expected $Expected, got $actual); the download was removed, re-run to retry."
    }
}

function Expand-Zip([string]$Zip, [string]$Destination) {
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $tar = Get-Command tar.exe -ErrorAction SilentlyContinue  # built into Windows 10 1803+, much faster
    if ($tar) {
        if ((Invoke-Native $tar.Source @('-xf', $Zip, '-C', $Destination)) -eq 0) { return }
    }
    Expand-Archive -Path $Zip -DestinationPath $Destination -Force
}

function Add-UserPath([string]$Dir) {
    # User-level PATH (HKCU), first entry: no administrator rights needed. Also this session.
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @($user -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $Dir.TrimEnd('\') })
    if (-not $user -or ($user -split ';')[0].TrimEnd('\') -ne $Dir.TrimEnd('\')) {
        [Environment]::SetEnvironmentVariable('Path', ((@($Dir) + $parts) -join ';'), 'User')
        Write-Host "    put $Dir first in your user PATH (new terminals pick it up)"
    }
    $session = @($env:Path -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ne $Dir.TrimEnd('\') })
    $env:Path = ((@($Dir) + $session) -join ';')
}

function Repair-ShadowedTool([string]$Exe, [string]$Dir) {
    # Windows puts the machine PATH before the user PATH, so an older copy installed for all
    # users (or earlier in PATH) wins in new terminals. Find the copy a new terminal would run;
    # if it is not ours, prepend our folder in your PowerShell profiles (your own files, no
    # admin rights; remove the marked block to undo).
    $order = @(([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';') +
        ([Environment]::GetEnvironmentVariable('Path', 'User') -split ';') | Where-Object { $_ })
    $first = $null
    foreach ($entry in $order) {
        $candidate = Join-Path ([Environment]::ExpandEnvironmentVariables($entry)) $Exe
        if (Test-Path $candidate -PathType Leaf) { $first = $candidate; break }
    }
    $ours = Join-Path $Dir $Exe
    if (-not $first -or $first -eq $ours) { return }
    Write-Host "    another $Exe comes first on your PATH: $first" -ForegroundColor Yellow
    $marker = "# finwoven: use $Dir first"
    $line = "$marker`r`nif ((`$env:Path -split ';')[0] -ne '$Dir') { `$env:Path = '$Dir;' + `$env:Path }"
    $docs = [Environment]::GetFolderPath('MyDocuments')
    foreach ($profileDir in @('WindowsPowerShell', 'PowerShell')) {  # Windows PowerShell 5.1 and 7
        $profilePath = Join-Path $docs "$profileDir\profile.ps1"
        if ((Test-Path $profilePath) -and (Select-String -Path $profilePath -SimpleMatch $marker -Quiet)) { continue }
        New-Item -ItemType Directory -Force -Path (Split-Path $profilePath -Parent) | Out-Null
        Add-Content -Path $profilePath -Value "`r`n$line" -Encoding UTF8
        Write-Host "    added a line to $profilePath so new PowerShell windows use $ours"
    }
    Write-Host "    In a window that is already open, run: `$env:Path = '$Dir;' + `$env:Path"
}

$Backend = Join-Path $RepoRoot 'backend'

function Invoke-Uv([string[]]$UvArgs, [string]$What) {
    $code = Invoke-Native 'uv' $UvArgs
    if ($code -ne 0) { throw "$What failed (exit code $code); see the messages above" }
}

function Invoke-Dev([string[]]$DevArgs) {
    Invoke-Uv (@('run', '--project', $Backend, '--no-sync', 'python', $DevPy) + $DevArgs) "dev.py $($DevArgs[0])"
}

function Get-DevEnv([string]$Key) {
    $value = Get-NativeOutput 'uv' @('run', '--project', $Backend, '--no-sync', 'python', $DevPy, 'get-env', $Key)
    if (-not $value) { throw "could not read $Key from .env" }
    return ($value | Select-Object -Last 1).Trim()
}

New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
$Downloads = Join-Path $ToolsDir 'downloads'
New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
Write-Host "Tools folder: $ToolsDir"

# ------------------------------------------------------------------ uv + Python
$localBin = Join-Path $env:USERPROFILE '.local\bin'
if (Test-Path $localBin) { Add-UserPath $localBin }
if (-not $SkipUv) {
    Write-Step "uv $UvVersion (per user)"
    $current = $null
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        $current = (Get-NativeOutput 'uv' @('--version') | Select-Object -First 1) -replace '^uv\s+(\S+).*$', '$1'
    }
    if ($current -ne $UvVersion) {
        $code = Invoke-Native 'powershell.exe' @('-NoProfile', '-ExecutionPolicy', 'ByPass', '-Command',
            "irm https://astral.sh/uv/$UvVersion/install.ps1 | iex")
        if ($code -ne 0) { throw 'uv install failed (proxy or blocked astral.sh / github.com? see the message above)' }
        Add-UserPath $localBin
    }
    Write-Step "Python $PythonVersion (managed by uv)"
    Invoke-Uv @('python', 'install', $PythonVersion) 'uv python install (if it says UnknownIssuer or invalid peer certificate, your network re-signs HTTPS with a certificate that is not in the Windows store; ask IT)'
}
Invoke-Uv @('sync', '--locked', '--project', $Backend) 'uv sync (proxy blocking pypi.org? see the message above)'

Write-Step '.env (per-device secrets)'
Invoke-Dev @('init-secrets')
Invoke-Dev @('set-env', 'FINWOVEN_SERVICE_MODE', 'user')

# ------------------------------------------------------------------ Node.js (zip)
if (-not $SkipNode) {
    Write-Step "Node.js $NodeVersion (zip, per user)"
    $nodeDir = Join-Path $ToolsDir "node-v$NodeVersion-win-x64"
    if (-not (Test-Path (Join-Path $nodeDir 'node.exe'))) {
        $zip = Join-Path $Downloads "node-v$NodeVersion-win-x64.zip"
        $sums = Join-Path $Downloads "node-v$NodeVersion-SHASUMS256.txt"
        Get-File "https://nodejs.org/dist/v$NodeVersion/SHASUMS256.txt" $sums
        Get-File "https://nodejs.org/dist/v$NodeVersion/node-v$NodeVersion-win-x64.zip" $zip
        $expected = ((Get-Content $sums | Where-Object { $_ -match "node-v$NodeVersion-win-x64\.zip$" }) -split '\s+')[0]
        Assert-Sha256 $zip $expected
        Expand-Zip $zip $ToolsDir
    }
    Add-UserPath $nodeDir
    Invoke-Checked (Join-Path $nodeDir 'node.exe') @('--version') 'Node.js'
}

# ------------------------------------------------------------------ Java 21 (zip)
$javaHome = $null
if (-not $SkipJava) {
    Write-Step 'Java 21 (Temurin JRE zip, per user)'
    $query = 'architecture=x64&image_type=jre&os=windows&vendor=eclipse&jvm_impl=hotspot&heap_size=normal'
    if ($JavaRelease) {
        $release = Get-Json "https://api.adoptium.net/v3/assets/release_name/eclipse/$([Uri]::EscapeDataString($JavaRelease))?$query"
    } else {
        $release = @(Get-Json "https://api.adoptium.net/v3/assets/feature_releases/21/ga?$query&page_size=1&sort_order=DESC")[0]
    }
    $pkg = @($release.binaries | Where-Object { $_.package.name -like '*.zip' })[0].package
    $name = $release.release_name
    $javaHome = Join-Path $ToolsDir "$name-jre"
    if (-not (Test-Path (Join-Path $javaHome 'bin\java.exe'))) {
        $zip = Join-Path $Downloads $pkg.name
        Get-File $pkg.link $zip
        Assert-Sha256 $zip $pkg.checksum
        $staging = Join-Path $ToolsDir 'java-staging'
        Remove-Item $staging -Recurse -Force -ErrorAction SilentlyContinue
        Expand-Zip $zip $staging
        $inner = Get-ChildItem $staging -Directory | Select-Object -First 1
        Move-Item $inner.FullName $javaHome
        Remove-Item $staging -Recurse -Force
    }
    Write-Host "    Java $name at $javaHome"
} else {
    $javaHome = $env:JAVA_HOME
    if (-not $javaHome -or -not (Test-Path (Join-Path $javaHome 'bin\java.exe'))) {
        throw '-SkipJava needs JAVA_HOME pointing at a Java 21 install'
    }
}
$javaOut = (& cmd /c "`"$(Join-Path $javaHome 'bin\java.exe')`" -version 2>&1") -join ' '
if ($javaOut -notmatch 'version "21') { throw "Java at $javaHome is not Java 21 ($javaOut)" }
Invoke-Dev @('set-env', 'FINWOVEN_JAVA_HOME', $javaHome)

# ------------------------------------------------------------------ PostgreSQL 18.7 (binaries zip)
if (-not $SkipPostgres) {
    Write-Step "PostgreSQL $PgVersion (binaries zip, user process)"
    $pgRoot = Join-Path $ToolsDir "postgresql-$PgVersion"
    $pgBin = Join-Path $pgRoot 'pgsql\bin'
    $pgData = Join-Path $ToolsDir 'pgdata'
    if (-not (Test-Path (Join-Path $pgBin 'pg_ctl.exe'))) {
        # EDB publishes no checksum for this zip (the same applies to its installer used by
        # install.ps1); it is downloaded over HTTPS from EDB's site.
        $zip = Join-Path $Downloads $PgZip
        Get-File "https://get.enterprisedb.com/postgresql/$PgZip" $zip
        Expand-Zip $zip $pgRoot
        foreach ($extra in @('pgAdmin 4', 'StackBuilder', 'symbols')) {  # not needed; saves disk
            Remove-Item (Join-Path $pgRoot "pgsql\$extra") -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
    try {
        Invoke-Checked (Join-Path $pgBin 'postgres.exe') @('--version') 'PostgreSQL'
    } catch {
        throw "$($_.Exception.Message). If it says a DLL such as VCRUNTIME140.dll is missing, the Microsoft Visual C++ 2015-2022 runtime is needed; ask IT to install it (it is a standard package)."
    }
    Invoke-Dev @('set-env', 'FINWOVEN_PG_BIN', $pgBin)
    Invoke-Dev @('set-env', 'FINWOVEN_PG_DATA', $pgData)
    Invoke-Dev @('set-env', 'FINWOVEN_PG_CONF', (Join-Path $pgData 'postgresql.conf'))
    if (-not (Test-Path (Join-Path $pgData 'PG_VERSION'))) {
        $superUser = Get-DevEnv 'FINWOVEN_PG_SUPERUSER'
        $pwFile = Join-Path $env:TEMP "finwoven-pg-$([Guid]::NewGuid().ToString('N')).txt"
        try {
            # The superuser password goes to initdb through a temporary file, never the command line.
            Set-Content -Path $pwFile -Value (Get-DevEnv 'FINWOVEN_PG_SUPERUSER_PASSWORD') -NoNewline -Encoding ASCII
            Invoke-Checked (Join-Path $pgBin 'initdb.exe') @(
                '-D', $pgData, '-U', $superUser, "--pwfile=$pwFile", '-E', 'UTF8', '--no-locale',
                '--auth-host=scram-sha-256', '--auth-local=scram-sha-256'
            ) 'initdb'
        } finally {
            Remove-Item $pwFile -Force -ErrorAction SilentlyContinue
        }
    } else {
        Write-Host '    cluster already initialised; keeping it and the superuser password in .env'
    }
    Invoke-Dev @('configure-services', '--pg-conf', (Join-Path $pgData 'postgresql.conf'))
}

# ------------------------------------------------------------------ Neo4j Community (zip)
if (-not $SkipNeo4j) {
    Write-Step "Neo4j Community $Neo4jVersion (zip, user process)"
    $neo4jHome = Join-Path $ToolsDir "neo4j-community-$Neo4jVersion"
    if (-not (Test-Path (Join-Path $neo4jHome 'bin\neo4j.bat'))) {
        $zip = Join-Path $Downloads "neo4j-community-$Neo4jVersion-windows.zip"
        $sha = "$zip.sha256"
        Get-File "https://dist.neo4j.org/neo4j-community-$Neo4jVersion-windows.zip" $zip
        Get-File "https://dist.neo4j.org/neo4j-community-$Neo4jVersion-windows.zip.sha256" $sha
        Assert-Sha256 $zip ((Get-Content $sha -Raw).Trim() -split '\s+')[0]
        Expand-Zip $zip $ToolsDir
    }
    $neo4jConf = Join-Path $neo4jHome 'conf\neo4j.conf'
    Invoke-Dev @('set-env', 'FINWOVEN_NEO4J_HOME', $neo4jHome)
    Invoke-Dev @('set-env', 'FINWOVEN_NEO4J_CONF', $neo4jConf)
    Invoke-Dev @('configure-services', '--neo4j-conf', $neo4jConf)
    if (-not (Test-Path (Join-Path $neo4jHome 'data\dbms\auth.ini'))) {
        $env:JAVA_HOME = $javaHome
        $env:NEO4J_HOME = $neo4jHome
        Invoke-Checked (Join-Path $neo4jHome 'bin\neo4j-admin.bat') @(
            'dbms', 'set-initial-password', (Get-DevEnv 'FINWOVEN_NEO4J_PASSWORD')
        ) 'neo4j-admin set-initial-password'
    }
}

if (-not $NoStart) {
    Write-Step 'Starting PostgreSQL and Neo4j as your own processes'
    if (-not $SkipPostgres) { Start-UserPostgres }
    if (-not $SkipNeo4j) { Start-UserNeo4j }
}

if (Test-Path (Join-Path $localBin 'uv.exe')) { Repair-ShadowedTool 'uv.exe' $localBin }
if (-not $SkipNode) { Repair-ShadowedTool 'node.exe' (Join-Path $ToolsDir "node-v$NodeVersion-win-x64") }

Write-Step 'Done. Next (same window): uv run --project backend python scripts\dev.py doctor --require-services'
