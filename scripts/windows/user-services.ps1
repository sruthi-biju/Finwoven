#Requires -Version 5.1
<#
  Shared helpers for the no-admin ("user mode") setup made by install-user.ps1.

  PostgreSQL and Neo4j run as ordinary processes of the signed-in user, from folders under the
  user profile, bound to 127.0.0.1. Nothing is a Windows service, so nothing needs elevation.
  They stop when you run stop-services.ps1, sign out or restart; start-services.ps1 starts them
  again. Dot-source this file; it defines functions only.
#>

if ($PSVersionTable.PSEdition -eq 'Desktop' -and $env:PSModulePath -match 'PowerShell\\7') {
    # Windows PowerShell 5.1 started from PowerShell 7 inherits 7's module path, which hides
    # 5.1's own modules (Get-FileHash, Expand-Archive, Get-CimInstance). Use 5.1's default path.
    $env:PSModulePath = @(
        (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'WindowsPowerShell\Modules'),
        (Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
        (Join-Path $env:SystemRoot 'system32\WindowsPowerShell\v1.0\Modules')
    ) -join ';'
}

$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$script:EnvFile = Join-Path $script:RepoRoot '.env'

function Get-FinwovenEnv([string]$Key, [string]$Default = '') {
    # Read one value from the git-ignored .env without needing uv or Python.
    if (Test-Path $script:EnvFile) {
        foreach ($line in Get-Content -Path $script:EnvFile -Encoding UTF8) {
            if ($line -match "^\s*$([regex]::Escape($Key))\s*=(.*)$") { return $Matches[1].Trim() }
        }
    }
    return $Default
}

function Test-UserMode { return (Get-FinwovenEnv 'FINWOVEN_SERVICE_MODE' 'service') -eq 'user' }

function Test-LocalPort([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $Port); return $true } catch { return $false } finally { $client.Dispose() }
}

function Wait-LocalPort([int]$Port, [int]$TimeoutSeconds, [string]$What, [string]$LogHint) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while (-not (Test-LocalPort $Port)) {
        if ((Get-Date) -gt $deadline) { throw "$What did not open 127.0.0.1:$Port within $TimeoutSeconds s. Look at $LogHint" }
        Start-Sleep -Seconds 2
    }
    Write-Host "127.0.0.1:$Port ready ($What)"
}

function Format-NativeLine($Item) {
    if ($Item -is [System.Management.Automation.ErrorRecord]) { return $Item.Exception.Message }
    return "$Item"
}

function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    # Windows PowerShell 5.1 turns a program's stderr into a terminating error under
    # ErrorActionPreference=Stop whenever output is redirected (for example a log file). Run with
    # Continue, print every line as plain text, and let the caller judge the exit code.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host (Format-NativeLine $_) }
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
}

function Get-NativeOutput([string]$Exe, [string[]]$Arguments) {
    # Like Invoke-Native but returns stdout lines; stderr lines are shown, not returned.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = @(& $Exe @Arguments 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Host $_.Exception.Message } else { "$_" }
        })
        if ($LASTEXITCODE -ne 0) { return $null }
        return $lines
    } finally {
        $ErrorActionPreference = $old
    }
}

function Get-PolicyMessage([string]$What, [string]$Exe, [string]$Message) {
    if ($Message -match 'group policy|AppLocker|blocked|not allowed|Software Restriction|Device Guard|WDAC') {
        return "$What was blocked by a device policy (AppLocker, WDAC or similar) for $Exe. Ask IT to allow programs in $(Split-Path $Exe -Parent), or use a device where you can install software."
    }
    return "$What failed to start ($Exe): $Message"
}

function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$What) {
    # Runs a short-lived program and turns the usual work-laptop failures into a clear message.
    try {
        $code = Invoke-Native $Exe $Arguments
    } catch {
        throw (Get-PolicyMessage $What $Exe $_.Exception.Message)
    }
    if ($code -ne 0) { throw "$What failed (exit code $code)" }
}

function ConvertTo-ArgumentString([string[]]$Arguments) {
    ($Arguments | ForEach-Object { if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ } }) -join ' '
}

function Invoke-Unpiped([string]$Exe, [string[]]$Arguments, [string]$What) {
    # For pg_ctl start: it leaves postgres.exe running and that process inherits open handles.
    # Capturing pg_ctl's output through a pipe would then wait for postgres to exit, so run it
    # with the console's own handles and only wait for pg_ctl itself.
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = ConvertTo-ArgumentString $Arguments
    $psi.UseShellExecute = $false
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
    } catch {
        throw (Get-PolicyMessage $What $Exe $_.Exception.Message)
    }
    $proc.WaitForExit()
    if ($proc.ExitCode -ne 0) { throw "$What failed (exit code $($proc.ExitCode))" }
}

function Get-PgPaths {
    $bin = Get-FinwovenEnv 'FINWOVEN_PG_BIN'
    $data = Get-FinwovenEnv 'FINWOVEN_PG_DATA'
    if (-not $bin -or -not $data) { throw 'FINWOVEN_PG_BIN / FINWOVEN_PG_DATA are not set in .env. Run scripts\windows\install-user.ps1 first.' }
    return @{ Bin = $bin; Data = $data; Ctl = (Join-Path $bin 'pg_ctl.exe'); Log = (Join-Path (Split-Path $data -Parent) 'logs\postgresql.log') }
}

function Start-UserPostgres([int]$TimeoutSeconds = 120) {
    $p = Get-PgPaths
    $port = [int](Get-FinwovenEnv 'FINWOVEN_PG_PORT' '5432')
    if (Test-LocalPort $port) { Write-Host "PostgreSQL: 127.0.0.1:$port already in use (running?)"; return }
    New-Item -ItemType Directory -Force -Path (Split-Path $p.Log -Parent) | Out-Null
    Write-Host 'starting PostgreSQL (user process)'
    # pg_ctl starts the server with a restricted token, so it also works from an admin shell.
    Invoke-Unpiped $p.Ctl @('start', '-D', $p.Data, '-l', $p.Log, '-w', '-t', "$TimeoutSeconds") 'PostgreSQL'
    Wait-LocalPort $port $TimeoutSeconds 'PostgreSQL' $p.Log
}

function Test-UserPostgresRunning {
    $p = Get-PgPaths
    # Output goes to a temp file so pg_ctl's stderr cannot become a PowerShell error (5.1).
    $out = [IO.Path]::GetTempFileName()
    try {
        $proc = Start-Process -FilePath $p.Ctl -ArgumentList @('status', '-D', "`"$($p.Data)`"") `
            -NoNewWindow -Wait -PassThru -RedirectStandardOutput $out -RedirectStandardError "$out.err"
        return ($proc.ExitCode -eq 0)
    } finally {
        Remove-Item $out, "$out.err" -Force -ErrorAction SilentlyContinue
    }
}

function Stop-UserPostgres {
    $p = Get-PgPaths
    if (-not (Test-UserPostgresRunning)) { Write-Host 'PostgreSQL already stopped'; return }
    Write-Host 'stopping PostgreSQL'
    Invoke-Checked $p.Ctl @('stop', '-D', $p.Data, '-m', 'fast', '-w') 'PostgreSQL stop'
}

function Get-Neo4jPaths {
    $neoHome = Get-FinwovenEnv 'FINWOVEN_NEO4J_HOME'
    $java = Get-FinwovenEnv 'FINWOVEN_JAVA_HOME'
    if (-not $neoHome -or -not $java) { throw 'FINWOVEN_NEO4J_HOME / FINWOVEN_JAVA_HOME are not set in .env. Run scripts\windows\install-user.ps1 first.' }
    return @{ Home = $neoHome; Java = $java; Bat = (Join-Path $neoHome 'bin\neo4j.bat'); Log = (Join-Path $neoHome 'logs\console.log') }
}

function Get-UserNeo4jProcesses([string]$NeoHome) {
    # Neo4j runs as java.exe; find ours by its install folder on the command line.
    $needle = $NeoHome.ToLowerInvariant()
    Get-CimInstance Win32_Process -Filter "Name = 'java.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.ToLowerInvariant().Contains($needle) }
}

function Start-UserNeo4j([int]$TimeoutSeconds = 180) {
    $n = Get-Neo4jPaths
    $port = [int](Get-FinwovenEnv 'FINWOVEN_NEO4J_BOLT_PORT' '7687')
    if (Test-LocalPort $port) { Write-Host "Neo4j: 127.0.0.1:$port already in use (running?)"; return }
    New-Item -ItemType Directory -Force -Path (Split-Path $n.Log -Parent) | Out-Null
    Write-Host 'starting Neo4j (user process, console mode in the background)'
    $env:JAVA_HOME = $n.Java
    $env:NEO4J_HOME = $n.Home
    try {
        Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -WorkingDirectory $n.Home `
            -ArgumentList @('/c', "`"`"$($n.Bat)`" console > `"$($n.Log)`" 2>&1`"") | Out-Null
    } catch {
        throw "Neo4j could not be started: $($_.Exception.Message)"
    }
    Wait-LocalPort $port $TimeoutSeconds 'Neo4j' $n.Log
}

function Stop-UserNeo4j([int]$TimeoutSeconds = 60) {
    $n = Get-Neo4jPaths
    $procs = @(Get-UserNeo4jProcesses $n.Home)
    if (-not $procs) { Write-Host 'Neo4j already stopped'; return }
    Write-Host 'stopping Neo4j'
    foreach ($proc in $procs) {
        # No service manager to ask for a clean shutdown: end the process. Neo4j replays its
        # transaction log on the next start, so committed data is kept.
        Stop-Process -Id $proc.ProcessId -ErrorAction SilentlyContinue
    }
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while (@(Get-UserNeo4jProcesses $n.Home).Count -gt 0) {
        if ((Get-Date) -gt $deadline) { throw 'Neo4j did not stop; end java.exe in Task Manager' }
        Start-Sleep -Seconds 1
    }
}
