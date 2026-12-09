#Requires -Version 5.1
# Stop local PostgreSQL and Neo4j (idempotent): Windows services, or user-mode processes when
# FINWOVEN_SERVICE_MODE=user (install-user.ps1).
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'user-services.ps1')

if (Test-UserMode) {
    Stop-UserNeo4j
    Stop-UserPostgres
    Write-Host 'stopped'
    return
}

foreach ($name in @($Neo4jService, $PgService)) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $svc) { Write-Host "$name not installed"; continue }
    if ($svc.Status -ne 'Stopped') { Write-Host "stopping $name"; Stop-Service -Name $name }
    else { Write-Host "$name already stopped" }
}
