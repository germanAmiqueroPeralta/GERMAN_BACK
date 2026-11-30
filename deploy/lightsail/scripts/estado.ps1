<#
.SYNOPSIS
  Estado de SICNA en Lightsail: instancia, IP estática, base, distribución, URL, contenedores y costo.

.DESCRIPTION
  Solo lectura. El costo se ESTIMA con los precios de los bundles (get-bundles...) y las horas que lleva
  creado cada recurso (Lightsail cobra por hora, encendido o detenido). Con -CostoReal además se consulta
  Cost Explorer (aws ce; cuesta US$ 0,01 por consulta y la SCP de la cuenta puede bloquearlo).

.EXAMPLE
  .\estado.ps1
  .\estado.ps1 -SinSsh          # sin entrar a la instancia
  .\estado.ps1 -CostoReal
#>
[CmdletBinding()]
param([string]$Region = 'us-east-1', [switch]$SinSsh, [switch]$CostoReal)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -Region $Region
[void](Test-CredencialesAws)
$N = $script:Nombres
$ahora = (Get-Date).ToUniversalTime()
$inicioMes = New-Object DateTime ($ahora.Year, $ahora.Month, 1, 0, 0, 0, [DateTimeKind]::Utc)
$filasCosto = New-Object System.Collections.ArrayList

function Add-Costo([string]$Recurso, $Creado, [double]$PrecioMes) {
    if ($null -eq $Creado) { return }
    $desde = ([DateTime]$Creado).ToUniversalTime()
    if ($desde -lt $inicioMes) { $desde = $inicioMes }
    $horas = [Math]::Max(0, ($ahora - $desde).TotalHours)
    [void]$filasCosto.Add([pscustomobject]@{ Recurso = $Recurso; Horas = [Math]::Round($horas, 1); UsdMes = $PrecioMes; UsdEsteMes = [Math]::Round($horas * $PrecioMes / 730, 2) })
}
function ConvertFrom-FechaAws($v) {
    if ($null -eq $v) { return $null }
    if ($v -is [DateTime]) { return $v }
    $d = 0.0
    if ([double]::TryParse("$v", [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$d)) { return [DateTimeOffset]::FromUnixTimeMilliseconds([long]($d * 1000)).UtcDateTime }
    return [DateTime]::Parse("$v", [Globalization.CultureInfo]::InvariantCulture)
}

$precios = @{}
foreach ($b in (Invoke-Aws -Argumentos @('lightsail', 'get-bundles', '--include-inactive') -Json).bundles) { $precios["i:$($b.bundleId)"] = [double]$b.price }
foreach ($b in (Invoke-Aws -Argumentos @('lightsail', 'get-relational-database-bundles', '--include-inactive') -Json).bundles) { $precios["d:$($b.bundleId)"] = [double]$b.price }
foreach ($b in (Invoke-Aws -Argumentos @('lightsail', 'get-distribution-bundles') -Json).bundles) { $precios["c:$($b.bundleId)"] = [double]$b.price }

Write-Paso "Instancia $($N.Instancia)"
$i = Get-Instancia
if ($i) {
    Write-Info "estado: $($i.state.name)  bundle: $($i.bundleId)  blueprint: $($i.blueprintId)  IP pública: $($i.publicIpAddress)  zona: $($i.location.availabilityZone)"
    $puertos = Invoke-Aws -Argumentos @('lightsail', 'get-instance-port-states', '--instance-name', $N.Instancia) -Json -PermitirFallo
    if ($puertos) { Write-Info ('firewall: ' + (($puertos.portStates | ForEach-Object { "$($_.fromPort)/$($_.protocol) $($_.state) [$(@($_.cidrs) -join ',')]" }) -join '; ')) }
    Add-Costo "instancia $($i.bundleId)" (ConvertFrom-FechaAws $i.createdAt) $precios["i:$($i.bundleId)"]
} else { Write-Info 'no existe' }

Write-Paso "IP estática $($N.IpEstatica)"
$ip = Get-IpEstatica
if ($ip) {
    Write-Info "$($ip.ipAddress)  asociada: $($ip.isAttached) $($ip.attachedTo)"
    if (-not $ip.isAttached) { Write-Aviso 'Una IP estática SIN asociar se cobra (US$ 0,005/h). Asóciala o bórrala con borrar.ps1.' }
} else { Write-Info 'no existe' }

Write-Paso "Base de datos $($N.BaseDatos)"
$db = Get-BaseDatos
if ($db) {
    Write-Info "estado: $($db.state)  bundle: $($db.relationalDatabaseBundleId)  motor: $($db.engine) $($db.engineVersion)  pública: $($db.publiclyAccessible)"
    Write-Info "endpoint privado: $($db.masterEndpoint.address):$($db.masterEndpoint.port)"
    Add-Costo "base $($db.relationalDatabaseBundleId)" (ConvertFrom-FechaAws $db.createdAt) $precios["d:$($db.relationalDatabaseBundleId)"]
} else { Write-Info 'no existe' }

Write-Paso "Distribución $($N.Distribucion)"
$d = Get-Distribucion
if ($d) {
    Write-Info "estado: $($d.status)  habilitada: $($d.isEnabled)  bundle: $($d.bundleId)  origen: $($d.origin.name) ($($d.origin.protocolPolicy))"
    Write-Host "      URL: https://$($d.domainName)" -ForegroundColor Green
    Add-Costo "distribución $($d.bundleId)" (ConvertFrom-FechaAws $d.createdAt) $precios["c:$($d.bundleId)"]
    try {
        $r = Invoke-Curl "https://$($d.domainName)/api" 'GET' $null @() 15
        Write-Info "GET /api -> HTTP $($r.Codigo) (X-Instance: $(Get-Cabecera $r.Cabeceras 'X-Instance'))"
    } catch { Write-Aviso "GET /api falló: $($_.Exception.Message)" }
} else { Write-Info 'no existe' }

if (-not $SinSsh -and $i -and $i.state.name -eq 'running' -and (Test-Path -LiteralPath $script:ArchivoLlave)) {
    Write-Paso 'Contenedores (sicna.sh estado)'
    $ipSsh = if ($ip -and $ip.isAttached) { $ip.ipAddress } else { $i.publicIpAddress }
    try { Invoke-SicnaRemoto $ipSsh 'estado' } catch { Write-Aviso "No se pudo entrar por SSH ($($_.Exception.Message)). Si cambió tu IP pública, ejecuta encender.ps1 (actualiza el firewall del puerto 22)." }
}

Write-Paso 'Costo estimado de este mes (precio del bundle x horas desde la creación o desde el día 1)'
if ($filasCosto.Count -gt 0) {
    $filasCosto | Format-Table Recurso, Horas, @{ Label = 'USD/mes'; Expression = { '{0,7:N2}' -f $_.UsdMes }; Align = 'Right' }, @{ Label = 'USD este mes'; Expression = { '{0,7:N2}' -f $_.UsdEsteMes }; Align = 'Right' } -AutoSize | Out-String | Write-Host
    $suma = ($filasCosto | Measure-Object UsdEsteMes -Sum).Sum
    $mes = ($filasCosto | Measure-Object UsdMes -Sum).Sum
    Write-Info ("Estimado del mes: ~US$ {0:N2}; ritmo actual US$ {1:N2}/mes (~US$ {2:N2}/día), encendido o detenido." -f $suma, $mes, ($mes * 24 / 730))
    Write-Info 'Es una estimación: no incluye transferencia por encima de la incluida ni snapshots. Los recursos borrados ya no aparecen aquí.'
} else { Write-Info 'No hay recursos de SICNA en Lightsail: el costo corriente es US$ 0.' }
Write-Info 'Créditos restantes y gasto real: consola de AWS > Billing and Cost Management (tarjeta del plan gratuito).'

if ($CostoReal) {
    $desde = $inicioMes.ToString('yyyy-MM-dd'); $hasta = $ahora.AddDays(1).ToString('yyyy-MM-dd')
    $ce = Invoke-Aws -Argumentos @('ce', 'get-cost-and-usage', '--time-period', "Start=$desde,End=$hasta", '--granularity', 'MONTHLY',
        '--metrics', 'UnblendedCost', '--group-by', 'Type=DIMENSION,Key=SERVICE') -Json -PermitirFallo
    if ($null -eq $ce) { Write-Aviso "Cost Explorer no disponible en esta cuenta (SCP o sin activar): $script:UltimoErrorAws" }
    else {
        foreach ($g in $ce.ResultsByTime[0].Groups) { $usd = [double]$g.Metrics.UnblendedCost.Amount; if ([Math]::Abs($usd) -ge 0.005) { Write-Info ("{0,-45} US$ {1,8:N2}" -f $g.Keys[0], $usd) } }
    }
}
