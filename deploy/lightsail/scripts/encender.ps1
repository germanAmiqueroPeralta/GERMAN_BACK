<#
.SYNOPSIS
  Enciende la base sicna-pg y la instancia sicna-app, actualiza el firewall del puerto 22 a tu IP actual
  y espera a que SICNA responda por la distribución.
.NOTES
  Los contenedores tienen restart: unless-stopped, así que Docker los levanta solo al arrancar la instancia.
  La IP estática se conserva (la distribución sigue apuntando al mismo origen).
#>
[CmdletBinding()]
param([string]$Region = 'us-east-1', [int]$TimeoutMinutos = 20)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -Region $Region
[void](Test-CredencialesAws)
$N = $script:Nombres

$db = Get-BaseDatos
if ($null -eq $db) { throw "No existe la base $($N.BaseDatos): despliega con desplegar.ps1 -Confirmado" }
if ($db.state -eq 'stopped') {
    [void](Invoke-Aws -Argumentos @('lightsail', 'start-relational-database', '--relational-database-name', $N.BaseDatos) -Json)
    Write-Ok "Base $($N.BaseDatos): encendiéndose"
} else { Write-Info "Base $($N.BaseDatos): $($db.state)" }

$i = Get-Instancia
if ($null -eq $i) { throw "No existe la instancia $($N.Instancia)" }
if ($i.state.name -eq 'stopped') {
    [void](Invoke-Aws -Argumentos @('lightsail', 'start-instance', '--instance-name', $N.Instancia) -Json)
    Write-Ok "Instancia $($N.Instancia): encendiéndose"
} else { Write-Info "Instancia $($N.Instancia): $($i.state.name)" }

Wait-Condicion "Base $($N.BaseDatos) disponible" -TimeoutSeg ($TimeoutMinutos * 60) -IntervaloSeg 20 -Condicion {
    $x = Get-BaseDatos; $script:EstadoEspera = $x.state; ($script:EstadoEspera -eq 'available')
}
Wait-Condicion "Instancia $($N.Instancia) en running" -TimeoutSeg 600 -IntervaloSeg 10 -Condicion {
    $x = Get-Instancia; $script:EstadoEspera = $x.state.name; ($script:EstadoEspera -eq 'running')
}
Set-FirewallInstancia -IpSsh (Get-IpPublicaLocal)

$d = Get-Distribucion
if ($d) {
    $url = "https://$($d.domainName)"
    Wait-Condicion "SICNA responde GET /api 200 por $url" -TimeoutSeg 600 -IntervaloSeg 15 -Condicion {
        $r = Invoke-Curl "$url/api" 'GET' $null @() 15; $script:EstadoEspera = "HTTP $($r.Codigo)"; ($r.Codigo -eq 200)
    }
    $b = Test-BalanceoApi -Base $url -Veces 6
    Write-Info "X-Instance: $($b.Secuencia)"
    Write-Host "SICNA encendido: $url" -ForegroundColor Green
}
