#Requires -Version 5.1
# Show the state of the local PostgreSQL and Neo4j services and their ports.
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j')

foreach ($name in @($PgService, $Neo4jService)) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($svc) { Write-Host ("{0,-20} {1}" -f $name, $svc.Status) } else { Write-Host ("{0,-20} not installed" -f $name) }
}
foreach ($port in @(5432, 7474, 7687)) {
    $listening = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listening) {
        $addresses = ($listening | Select-Object -ExpandProperty LocalAddress -Unique) -join ', '
        Write-Host ("port {0,-6} listening on {1}" -f $port, $addresses)
    } else {
        Write-Host ("port {0,-6} not listening" -f $port)
    }
}
