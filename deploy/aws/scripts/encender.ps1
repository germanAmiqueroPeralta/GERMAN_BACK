<#
.SYNOPSIS
  Enciende las dos RDS y luego la EC2 de SICNA; los contenedores arrancan solos (restart: unless-stopped).
#>
[CmdletBinding()]
param([string]$NombrePila = 'sicna', [string]$Region = 'us-east-2')

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region
[void](Test-CredencialesAws)
$s = Get-SalidasPila
if ($null -eq $s) { throw "No existe la pila '$NombrePila'" }

Write-Paso 'Encendiendo las RDS (primero las bases, para que el backend conecte al arrancar)'
foreach ($id in @($s.IdRdsPostgres, $s.IdRdsSqlServer)) {
    $estado = Invoke-Aws -Argumentos @('rds', 'describe-db-instances', '--db-instance-identifier', $id, '--query', 'DBInstances[0].DBInstanceStatus') -Texto
    if ($estado -eq 'stopped') {
        [void](Invoke-Aws -Argumentos @('rds', 'start-db-instance', '--db-instance-identifier', $id) -Texto)
        Write-Ok "${id}: encendiéndose"
    } else { Write-Info "${id}: $estado" }
}
foreach ($id in @($s.IdRdsPostgres, $s.IdRdsSqlServer)) {
    Write-Info "Esperando a $id (5-10 min)..."
    [void](Invoke-Aws -Argumentos @('rds', 'wait', 'db-instance-available', '--db-instance-identifier', $id) -Texto)
    Write-Ok "${id}: available"
}

Write-Paso 'Encendiendo la EC2'
[void](Invoke-Aws -Argumentos @('ec2', 'start-instances', '--instance-ids', $s.IdInstancia) -Texto)
[void](Invoke-Aws -Argumentos @('ec2', 'wait', 'instance-running', '--instance-ids', $s.IdInstancia) -Texto)
Write-Ok "$($s.IdInstancia): running"
Wait-SsmEnLinea $s.IdInstancia
Invoke-SicnaEc2 -IdInstancia $s.IdInstancia -Accion 'arrancar' -TimeoutSeg 900

Write-Paso 'Comprobando la URL pública'
$url = $s.UrlPublica.TrimEnd('/')
$ok = $false
for ($i = 0; $i -lt 18 -and -not $ok; $i++) {
    try {
        $r = Invoke-WebRequest -Uri "$url/api" -UseBasicParsing -TimeoutSec 15
        if ($r.StatusCode -eq 200) { $ok = $true; Write-Ok "GET /api -> 200 (X-Instance: $($r.Headers['X-Instance']))" }
    } catch { Start-Sleep -Seconds 10 }
}
if (-not $ok) { Write-Aviso 'Aún no responde (el ALB tarda ~1 min en marcar los destinos sanos). Revisa con .\estado.ps1' }
Write-Host "SICNA: $url" -ForegroundColor Green
