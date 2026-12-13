<#
.SYNOPSIS
  Detiene las EC2 y las dos RDS de SICNA para ahorrar créditos (la pila y los datos se conservan).
.NOTES
  Apagado SIGUE costando (aprox. US$ 1,5 por día): el ALB cobra por hora, sus IPv4 públicas también,
  se cobran los discos (EBS y almacenamiento de RDS) y ElastiCache Redis, que AWS no permite detener
  (~US$ 0,40/día). CloudFront no cobra sin tráfico.
  Con réplica de lectura, RDS no permite detener ni la principal ni la réplica: siguen encendidas y apagado
  cuesta ~US$ 2,4 por día.
  AWS vuelve a encender sola una RDS detenida a los 7 días: vuelve a ejecutar este script si sigue sin uso.
  Para no pagar nada, usa borrar.ps1.
#>
[CmdletBinding()]
param([string]$NombrePila = 'sicna', [string]$Region = 'us-east-2')

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region
[void](Test-CredencialesAws)
$s = Get-SalidasPila
if ($null -eq $s) { throw "No existe la pila '$NombrePila'" }

$ids = Get-IdsInstancias $s
Write-Paso "Deteniendo las $($ids.Count) EC2"
[void](Invoke-Aws -Argumentos (@('ec2', 'stop-instances', '--instance-ids') + $ids) -Texto)
Write-Ok "$($ids -join ', '): deteniéndose"

Write-Paso 'Deteniendo las RDS'
$aDetener = @($s.IdRdsPostgres, $s.IdRdsSqlServer)
if ($s['IdRdsPostgresReplica']) {
    Write-Aviso "$($s.IdRdsPostgres) y $($s.IdRdsPostgresReplica): con réplica de lectura RDS no permite detenerlas; siguen encendidas."
    $aDetener = @($s.IdRdsSqlServer)
}
foreach ($id in $aDetener) {
    $estado = Invoke-Aws -Argumentos @('rds', 'describe-db-instances', '--db-instance-identifier', $id, '--query', 'DBInstances[0].DBInstanceStatus') -Texto
    if ($estado -eq 'available') {
        [void](Invoke-Aws -Argumentos @('rds', 'stop-db-instance', '--db-instance-identifier', $id) -Texto)
        Write-Ok "${id}: deteniéndose"
    } else {
        Write-Aviso "${id}: está '$estado', no se detiene ahora (vuelve a intentarlo cuando esté 'available')"
    }
}

[void](Invoke-Aws -Argumentos (@('ec2', 'wait', 'instance-stopped', '--instance-ids') + $ids) -Texto -PermitirFallo)
Write-Host ''
Write-Aviso 'Sigue cobrándose ~US$ 1,5/día: ALB (hora + 2 IPv4 públicas), discos EBS, almacenamiento de RDS y Redis (no se puede detener).'
if ($s['IdRdsPostgresReplica']) { Write-Aviso 'Además siguen encendidas PostgreSQL y su réplica: en total ~US$ 2,4/día.' }
Write-Aviso 'AWS reinicia sola una RDS detenida después de 7 días. Para costo cero: .\borrar.ps1'
Write-Info 'Para volver: .\encender.ps1'
