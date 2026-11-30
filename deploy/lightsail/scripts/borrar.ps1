<#
.SYNOPSIS
  Borra TODO SICNA de Lightsail: distribución, instancia, IP estática, base (SIN snapshot final) y par de llaves.

.DESCRIPTION
  Exige -Confirmado (no hay preguntas interactivas). Sin él solo lista lo que borraría.
  Los datos de SICNA en PostgreSQL y la BDHIS_PRUEBA restaurada se PIERDEN (no hay snapshot final).
  Se conserva la carpeta local .secretos\ (secretos, contraseñas del seed, llave ya inútil): si vuelves a
  desplegar se reutilizan JWT_SECRET, AUDIT_CHAIN_KEY, etc.; el seed generará contraseñas nuevas.
  No se usa ningún bucket S3 en este despliegue (no hay nada que borrar allí).

.EXAMPLE
  .\borrar.ps1               # solo muestra qué se borraría
  .\borrar.ps1 -Confirmado
#>
[CmdletBinding()]
param([string]$Region = 'us-east-1', [switch]$Confirmado, [int]$TimeoutMinutos = 30)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -Region $Region
[void](Test-CredencialesAws)
$N = $script:Nombres

$d = Get-Distribucion; $i = Get-Instancia; $ip = Get-IpEstatica; $db = Get-BaseDatos; $k = Get-LlaveRemota
Write-Paso 'Recursos de SICNA en Lightsail'
Write-Info ("Distribución  {0,-12} {1}" -f $N.Distribucion, $(if ($d) { "https://$($d.domainName) ($($d.status))" } else { 'no existe' }))
Write-Info ("Instancia     {0,-12} {1}" -f $N.Instancia, $(if ($i) { $i.state.name } else { 'no existe' }))
Write-Info ("IP estática   {0,-12} {1}" -f $N.IpEstatica, $(if ($ip) { $ip.ipAddress } else { 'no existe' }))
Write-Info ("Base          {0,-12} {1}" -f $N.BaseDatos, $(if ($db) { "$($db.state) (se borra SIN snapshot final)" } else { 'no existe' }))
Write-Info ("Par de llaves {0,-12} {1}" -f $N.Llave, $(if ($k) { 'existe' } else { 'no existe' }))
if (-not $Confirmado) {
    Write-Aviso 'No se borró nada. Para borrar todo vuelve a ejecutar con -Confirmado.'
    exit 2
}

if ($d) {
    Write-Paso "Borrando la distribución $($N.Distribucion)"
    [void](Invoke-Aws -Argumentos @('lightsail', 'delete-distribution', '--distribution-name', $N.Distribucion) -Json)
    Wait-Condicion 'Distribución borrada' -TimeoutSeg ($TimeoutMinutos * 60) -IntervaloSeg 20 -Condicion {
        $x = Get-Distribucion; $script:EstadoEspera = if ($x) { $x.status } else { 'borrada' }; ($null -eq $x)
    }
}
if ($ip) {
    Write-Paso "Liberando la IP estática $($N.IpEstatica)"
    if ($ip.isAttached) { [void](Invoke-Aws -Argumentos @('lightsail', 'detach-static-ip', '--static-ip-name', $N.IpEstatica) -Json) }
    [void](Invoke-Aws -Argumentos @('lightsail', 'release-static-ip', '--static-ip-name', $N.IpEstatica) -Json)
    Write-Ok 'IP estática liberada'
}
if ($i) {
    Write-Paso "Borrando la instancia $($N.Instancia)"
    [void](Invoke-Aws -Argumentos @('lightsail', 'delete-instance', '--instance-name', $N.Instancia, '--force-delete-add-ons') -Json)
    Wait-Condicion 'Instancia borrada' -TimeoutSeg 900 -IntervaloSeg 15 -Condicion {
        $x = Get-Instancia; $script:EstadoEspera = if ($x) { $x.state.name } else { 'borrada' }; ($null -eq $x)
    }
}
if ($db) {
    Write-Paso "Borrando la base $($N.BaseDatos) (sin snapshot final)"
    [void](Invoke-Aws -Argumentos @('lightsail', 'delete-relational-database', '--relational-database-name', $N.BaseDatos, '--skip-final-snapshot') -Json)
    Wait-Condicion 'Base borrada' -TimeoutSeg ($TimeoutMinutos * 60) -IntervaloSeg 20 -Condicion {
        $x = Get-BaseDatos; $script:EstadoEspera = if ($x) { $x.state } else { 'borrada' }; ($null -eq $x)
    }
}
if ($k) {
    Write-Paso "Borrando el par de llaves $($N.Llave)"
    [void](Invoke-Aws -Argumentos @('lightsail', 'delete-key-pair', '--key-pair-name', $N.Llave) -Json)
    Write-Ok 'Par de llaves borrado (la copia local .secretos\sicna-llave.pem ya no sirve)'
}
Remove-Item -LiteralPath (Get-ArchivoKnownHosts) -Force -ErrorAction SilentlyContinue
$rest = Invoke-Aws -Argumentos @('lightsail', 'get-relational-database-snapshots') -Json -PermitirFallo
if ($rest -and @($rest.relationalDatabaseSnapshots | Where-Object { $_.fromRelationalDatabaseName -eq $N.BaseDatos }).Count -gt 0) {
    Write-Aviso "Quedan snapshots de $($N.BaseDatos) (se cobran): revisa 'aws lightsail get-relational-database-snapshots'."
}
Write-Host ''
Write-Ok 'SICNA borrado de Lightsail. Costo corriente: US$ 0. Se conserva .secretos\ en tu PC.'
