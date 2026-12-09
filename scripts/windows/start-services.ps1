#Requires -Version 5.1
# Start the local PostgreSQL and Neo4j Windows services (idempotent). Needs rights to start services.
[CmdletBinding()]
param([string]$PgService = 'postgresql-x64-18', [string]$Neo4jService = 'neo4j', [int]$TimeoutSeconds = 120)
$ErrorActionPreference = 'Stop'

foreach ($name in @($PgService, $Neo4jService)) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if (-not $svc) { throw "Service '$name' is not installed. Run scripts\windows\install.ps1 as Administrator." }
    if ($svc.Status -ne 'Running') {
        Write-Host "starting $name"
        Start-Service -Name $name
    } else {
        Write-Host "$name already running"
    }
}

# Wait until both ports accept connections on 127.0.0.1.
$ports = @(5432, 7687)
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
foreach ($port in $ports) {
    while ($true) {
        $client = New-Object Net.Sockets.TcpClient
        try { $client.Connect('127.0.0.1', $port); $client.Close(); Write-Host "127.0.0.1:$port ready"; break }
        catch { if ((Get-Date) -gt $deadline) { throw "port $port not ready after $TimeoutSeconds s" }; Start-Sleep -Seconds 2 }
        finally { $client.Dispose() }
    }
}
