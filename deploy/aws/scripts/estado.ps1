<#
.SYNOPSIS
  Estado de SICNA en AWS: salidas de la pila, EC2, Redis, RDS, salud de los destinos del ALB y costo del mes.
#>
[CmdletBinding()]
param(
    [string]$NombrePila = 'sicna',
    [string]$Region = 'us-east-2',
    [switch]$SinCosto
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region
[void](Test-CredencialesAws)

Write-Paso "Pila '$NombrePila'"
$s = Get-SalidasPila
if ($null -eq $s) { Write-Aviso 'La pila no existe (nada desplegado o ya se borró).'; return }
Write-Info "Estado: $($s._Estado)"
foreach ($k in ($s.Keys | Where-Object { $_ -ne '_Estado' } | Sort-Object)) { Write-Info ("{0,-24} {1}" -f $k, $s[$k]) }

$ids = Get-IdsInstancias $s
if ($ids.Count -gt 0) {
    Write-Paso "EC2 ($($ids.Count))"
    foreach ($id in $ids) {
        $ec2 = Invoke-Aws -Argumentos @('ec2', 'describe-instances', '--instance-ids', $id,
            '--query', "Reservations[0].Instances[0].{Estado:State.Name,Tipo:InstanceType,Zona:Placement.AvailabilityZone,Nombre:Tags[?Key=='Name']|[0].Value}") -Json
        $ssm = Invoke-Aws -Argumentos @('ssm', 'describe-instance-information', '--filters', "Key=InstanceIds,Values=$id",
            '--query', 'InstanceInformationList[0].PingStatus') -Texto -PermitirFallo
        Write-Info "$($ec2.Nombre) $id`: $($ec2.Estado) ($($ec2.Tipo), $($ec2.Zona)), SSM: $ssm"
    }
}

if ($s['IdRedis']) {
    Write-Paso 'ElastiCache Redis'
    $rg = Invoke-Aws -Argumentos @('elasticache', 'describe-replication-groups', '--replication-group-id', $s.IdRedis,
        '--query', 'ReplicationGroups[0].{Estado:Status,Nodo:CacheNodeType,Tls:TransitEncryptionEnabled}') -Json -PermitirFallo
    if ($rg) { Write-Info "$($s.IdRedis): $($rg.Estado) ($($rg.Nodo), TLS: $($rg.Tls))" }
}

Write-Paso 'RDS'
foreach ($id in @($s['IdRdsPostgres'], $s['IdRdsPostgresReplica'], $s['IdRdsSqlServer'])) {
    if (-not $id) { continue }
    $db = Invoke-Aws -Argumentos @('rds', 'describe-db-instances', '--db-instance-identifier', $id,
        '--query', 'DBInstances[0].{Estado:DBInstanceStatus,Clase:DBInstanceClass,Motor:Engine,Version:EngineVersion}') -Json -PermitirFallo
    if ($db) { Write-Info "${id}: $($db.Estado) ($($db.Motor) $($db.Version), $($db.Clase))" }
}

Write-Paso 'Salud de los destinos del ALB'
foreach ($tg in @(@{ N = 'api (backend-k en el puerto 8000+k de cada EC2)'; A = $s['GrupoDestinosApi'] }, @{ N = 'frontend (:3000 de cada EC2)'; A = $s['GrupoDestinosFrontend'] })) {
    if (-not $tg.A) { continue }
    $h = Invoke-Aws -Argumentos @('elbv2', 'describe-target-health', '--target-group-arn', $tg.A) -Json -PermitirFallo
    if ($h) {
        $txt = ($h.TargetHealthDescriptions | Sort-Object { $_.Target.Id }, { $_.Target.Port } | ForEach-Object { "$($_.Target.Id):$($_.Target.Port)=$($_.TargetHealth.State)" }) -join ', '
        Write-Info "$($tg.N): $txt"
    }
}

if ($s.ContainsKey('UrlPublica')) {
    Write-Paso 'Prueba rápida'
    try {
        $r = Invoke-WebRequest -Uri ($s.UrlPublica.TrimEnd('/') + '/api') -UseBasicParsing -TimeoutSec 15
        Write-Info "GET /api -> $($r.StatusCode) (X-Instance: $($r.Headers['X-Instance']))"
    } catch { Write-Aviso "GET /api falló: $($_.Exception.Message)" }
}

if (-not $SinCosto) {
    Write-Paso 'Costo del mes (Cost Explorer; cada consulta cuesta US$ 0,01)'
    $hoy = (Get-Date).ToUniversalTime()
    $desde = (Get-Date -Year $hoy.Year -Month $hoy.Month -Day 1).ToString('yyyy-MM-dd')
    $hasta = $hoy.AddDays(1).ToString('yyyy-MM-dd')
    $ce = Invoke-Aws -Argumentos @('ce', 'get-cost-and-usage', '--time-period', "Start=$desde,End=$hasta", '--granularity', 'MONTHLY',
        '--metrics', 'UnblendedCost', '--group-by', 'Type=DIMENSION,Key=SERVICE') -Json -PermitirFallo
    if ($null -eq $ce) {
        Write-Aviso 'Cost Explorer no disponible (se activa solo, hasta 24 h después de crear la cuenta, o falta permiso ce:GetCostAndUsage).'
    } else {
        $filas = foreach ($g in $ce.ResultsByTime[0].Groups) {
            [pscustomobject]@{ Servicio = $g.Keys[0]; USD = [double]$g.Metrics.UnblendedCost.Amount }
        }
        $filas | Where-Object { [Math]::Abs($_.USD) -ge 0.005 } | Sort-Object USD -Descending |
            Format-Table Servicio, @{ Label = 'USD'; Expression = { '{0,9:N2}' -f $_.USD }; Align = 'Right' } -AutoSize | Out-String | Write-Host
        $bruto = ($filas | Where-Object { $_.USD -gt 0 } | Measure-Object USD -Sum).Sum
        Write-Info ("Uso del mes antes de créditos: ~US$ {0:N2} (desde {1})" -f $bruto, $desde)
    }
    $plan = Invoke-Aws -Argumentos @('freetier', 'get-account-plan-state') -Json -PermitirFallo
    if ($plan -and $plan.PSObject.Properties['accountPlanRemainingCredits']) {
        Write-Info ("Créditos restantes del plan gratuito: {0} {1}" -f $plan.accountPlanRemainingCredits.amount, $plan.accountPlanRemainingCredits.unit)
    } else {
        Write-Info 'Créditos restantes: consola de AWS > Billing and Cost Management > Créditos (o la tarjeta del plan gratuito en la página de inicio).'
    }
}
