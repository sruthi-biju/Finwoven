#Requires -Version 5.1
# Stop the local PostgreSQL and Neo4j Windows services (idempotent).
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j')
$ErrorActionPreference = 'Stop'

foreach ($name in @($Neo4jService, $PgService)) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $svc) { Write-Host "$name not installed"; continue }
    if ($svc.Status -ne 'Stopped') { Write-Host "stopping $name"; Stop-Service -Name $name }
    else { Write-Host "$name already stopped" }
}
