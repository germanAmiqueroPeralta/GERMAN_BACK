<#
.SYNOPSIS
  Detiene la instancia sicna-app y la base sicna-pg (los datos se conservan).

.NOTES
  IMPORTANTE (cobro en Lightsail):
  - Instancias: "Your Lightsail instances are charged only when they're in the running or stopped state"
    (FAQ de Lightsail). Una instancia DETENIDA SE SIGUE COBRANDO al mismo precio del bundle.
  - Base administrada: la documentación disponible no dice que detenerla reduzca el cobro; se asume que se
    sigue cobrando el plan (verifícalo en Billing). Además, Lightsail la ENCIENDE SOLA después de 7 días
    detenida (aws lightsail stop-relational-database help).
  - La distribución y la IP estática (asociada) siguen igual.
  Detener sirve para cortar el acceso y el uso de CPU, NO para ahorrar créditos. Para dejar de gastar: borrar.ps1.
#>
[CmdletBinding()]
param([string]$Region = 'us-east-1', [switch]$SinEsperar)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -Region $Region
[void](Test-CredencialesAws)
$N = $script:Nombres

Write-Paso "Deteniendo la instancia $($N.Instancia)"
$i = Get-Instancia
if ($null -eq $i) { Write-Aviso 'La instancia no existe' }
elseif ($i.state.name -in @('stopped', 'stopping')) { Write-Ok "ya está $($i.state.name)" }
else {
    [void](Invoke-Aws -Argumentos @('lightsail', 'stop-instance', '--instance-name', $N.Instancia) -Json)
    Write-Ok 'deteniéndose'
}

Write-Paso "Deteniendo la base $($N.BaseDatos)"
$db = Get-BaseDatos
if ($null -eq $db) { Write-Aviso 'La base no existe' }
elseif ($db.state -eq 'available') {
    [void](Invoke-Aws -Argumentos @('lightsail', 'stop-relational-database', '--relational-database-name', $N.BaseDatos) -Json)
    Write-Ok 'deteniéndose'
} else { Write-Aviso "está '$($db.state)': no se detiene ahora (repite cuando esté 'available')" }

if (-not $SinEsperar -and $i) {
    Wait-Condicion "Instancia $($N.Instancia) detenida" -TimeoutSeg 600 -IntervaloSeg 10 -Condicion {
        $x = Get-Instancia; $script:EstadoEspera = $x.state.name; ($script:EstadoEspera -eq 'stopped')
    }
}
Write-Host ''
Write-Aviso 'Lightsail SIGUE COBRANDO la instancia detenida (mismo precio del bundle) y, según lo verificable, también la base.'
Write-Aviso 'La base se vuelve a encender sola a los 7 días. Para dejar de gastar créditos: .\borrar.ps1 -Confirmado'
Write-Info 'Para volver: .\encender.ps1'
