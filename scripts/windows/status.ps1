#Requires -Version 5.1
# Show the state of local PostgreSQL and Neo4j (services or user-mode processes) and their ports.
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j')
. (Join-Path $PSScriptRoot 'user-services.ps1')

if (Test-UserMode) {
    Write-Host 'mode: user processes (install-user.ps1)'
    try {
        $pg = Get-PgPaths
        $up = Test-UserPostgresRunning
        Write-Host ("{0,-20} {1}" -f 'postgresql', $(if ($up) { 'Running' } else { 'Stopped' }))
        Write-Host "  log: $($pg.Log)"
    } catch { Write-Host "postgresql           $($_.Exception.Message)" }
    try {
        $neo = Get-Neo4jPaths
        $running = @(Get-UserNeo4jProcesses $neo.Home).Count -gt 0
        Write-Host ("{0,-20} {1}" -f 'neo4j', $(if ($running) { 'Running' } else { 'Stopped' }))
        Write-Host "  log: $($neo.Log)"
    } catch { Write-Host "neo4j                $($_.Exception.Message)" }
} else {
    Write-Host 'mode: Windows services (install.ps1)'
    foreach ($name in @($PgService, $Neo4jService)) {
        $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
        if ($svc) { Write-Host ("{0,-20} {1}" -f $name, $svc.Status) } else { Write-Host ("{0,-20} not installed" -f $name) }
    }
}
$ports = @(
    [int](Get-FinwovenEnv 'FINWOVEN_PG_PORT' '5432'),
    [int](Get-FinwovenEnv 'FINWOVEN_NEO4J_HTTP_PORT' '7474'),
    [int](Get-FinwovenEnv 'FINWOVEN_NEO4J_BOLT_PORT' '7687')
)
foreach ($port in $ports) {
    $listening = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listening) {
        $addresses = ($listening | Select-Object -ExpandProperty LocalAddress -Unique) -join ', '
        Write-Host ("port {0,-6} listening on {1}" -f $port, $addresses)
    } else {
        Write-Host ("port {0,-6} not listening" -f $port)
    }
}
