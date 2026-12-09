#Requires -Version 5.1
# Start local PostgreSQL and Neo4j (idempotent). Service mode (install.ps1) starts the Windows
# services; user mode (install-user.ps1, FINWOVEN_SERVICE_MODE=user) starts them as your own
# processes without administrator rights.
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j', [int]$TimeoutSeconds = 120)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'user-services.ps1')

if (Test-UserMode) {
    Start-UserPostgres $TimeoutSeconds
    Start-UserNeo4j ([Math]::Max($TimeoutSeconds, 180))
    return
}

foreach ($name in @($PgService, $Neo4jService)) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $svc) { throw "Service '$name' is not installed. Run scripts\windows\install.ps1 as Administrator, or scripts\windows\install-user.ps1 if you have no administrator rights." }
    if ($svc.Status -ne 'Running') {
        Write-Host "starting $name"
        Start-Service -Name $name
    } else {
        Write-Host "$name already running"
    }
}

# Wait until both ports accept connections on 127.0.0.1.
$ports = @([int](Get-FinwovenEnv 'FINWOVEN_PG_PORT' '5432'), [int](Get-FinwovenEnv 'FINWOVEN_NEO4J_BOLT_PORT' '7687'))
foreach ($port in $ports) { Wait-LocalPort $port $TimeoutSeconds "port $port" 'scripts\windows\status.ps1' }
