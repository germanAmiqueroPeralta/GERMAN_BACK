<#
.SYNOPSIS
  Detiene la EC2 y las dos RDS de SICNA para ahorrar créditos (la pila y los datos se conservan).
.NOTES
  Apagado SIGUE costando (aprox. US$ 1 por día): el ALB cobra por hora, sus IPv4 públicas también,
  y se cobran los discos (EBS y almacenamiento de RDS). CloudFront no cobra sin tráfico.
  AWS vuelve a encender sola una RDS detenida a los 7 días: vuelve a ejecutar este script si sigue sin uso.
  Para no pagar nada, usa borrar.ps1.
#>
[CmdletBinding()]
param([string]$NombrePila = 'sicna', [string]$Region = 'us-east-1')

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region
[void](Test-CredencialesAws)
$s = Get-SalidasPila
if ($null -eq $s) { throw "No existe la pila '$NombrePila'" }

Write-Paso 'Deteniendo la EC2'
[void](Invoke-Aws -Argumentos @('ec2', 'stop-instances', '--instance-ids', $s.IdInstancia) -Texto)
Write-Ok "$($s.IdInstancia): deteniéndose"

Write-Paso 'Deteniendo las RDS'
foreach ($id in @($s.IdRdsPostgres, $s.IdRdsSqlServer)) {
    $estado = Invoke-Aws -Argumentos @('rds', 'describe-db-instances', '--db-instance-identifier', $id, '--query', 'DBInstances[0].DBInstanceStatus') -Texto
    if ($estado -eq 'available') {
        [void](Invoke-Aws -Argumentos @('rds', 'stop-db-instance', '--db-instance-identifier', $id) -Texto)
        Write-Ok "${id}: deteniéndose"
    } else {
        Write-Aviso "${id}: está '$estado', no se detiene ahora (vuelve a intentarlo cuando esté 'available')"
    }
}

[void](Invoke-Aws -Argumentos @('ec2', 'wait', 'instance-stopped', '--instance-ids', $s.IdInstancia) -Texto -PermitirFallo)
Write-Host ''
Write-Aviso 'Sigue cobrándose ~US$ 1/día: ALB (hora + 2 IPv4 públicas), discos EBS y almacenamiento de RDS.'
Write-Aviso 'AWS reinicia sola una RDS detenida después de 7 días. Para costo cero: .\borrar.ps1'
Write-Info 'Para volver: .\encender.ps1'
