<#
.SYNOPSIS
    Prueba de carga de SICNA en AWS con k6 (hasta 2 000 usuarios concurrentes) y evidencia del reparto
    de peticiones entre las réplicas del backend (backend-1..backend-N, N = ReplicasBackend de la pila).

.DESCRIPTION
    Crea un generador de carga TEMPORAL en us-east-2 y lo borra siempre al terminar (también si algo falla):
      - rol IAM + perfil de instancia 'sicna-k6-generador' (SSM core, lectura de las 3 credenciales de prueba
        en /sicna/usuarios/*, escritura en s3://sicna-respaldos-<cuenta>/carga/*),
      - grupo de seguridad 'sicna-k6-generador' sin reglas de entrada (sin SSH; se maneja con SSM),
      - EC2 Amazon Linux 2023 (por defecto c7i.xlarge) en la subred pública de la pila, con IP pública.
        Se apaga y termina sola a las 2 h aunque este script se interrumpa.
    Todo lleva la etiqueta sicna:proposito=prueba-carga.

    En el generador (SSM Run Command): sube límites (nofile, puertos efímeros, tcp_tw_reuse), instala k6
    (binario oficial verificado con SHA-256), descarga el script de k6 del bucket, lee las credenciales de
    SSM EN la instancia (nunca viajan en el texto del comando) y ejecuta k6 contra la URL de CloudFront.
    Los resultados se suben a s3://sicna-respaldos-<cuenta>/carga/<marca>/ y se descargan a
    tests/quality/resultados/aws-2000/<marca>/ junto con:
      contenedores.txt/json  conteo de líneas de acceso de backend-1..backend-N (docker logs) y docker stats
      reparto.png, reparto-tiempo.png, informe.md  (tests/quality/aws/informe_carga.py)

    Requisito previo (una vez): .\activar-mfa-coordinador.ps1  (clave TOTP del coordinador en SSM).

.PARAMETER SoloPlan
    Muestra lo que se crearía y el costo estimado; no crea nada.
.PARAMETER Confirmado
    Obligatorio para crear recursos y ejecutar la prueba.

.EXAMPLE
    .\prueba-carga.ps1 -SoloPlan
    .\prueba-carga.ps1 -Confirmado
    .\prueba-carga.ps1 -Modo escalones -Usuarios 2000 -Confirmado
#>
[CmdletBinding()]
param(
    [ValidateSet('directo', 'escalones')][string]$Modo = 'directo',
    [ValidateRange(1, 20000)][int]$Usuarios = 2000,
    # Cantidad de coordinadores (los primeros N usuarios; el resto son padres). -1 = mezcla original 70 % / 30 %.
    [ValidateRange(-1, 20000)][int]$Coordinadores = -1,
    [string]$TipoInstancia = 'c7i.xlarge',
    [ValidateRange(10, 3600)][int]$DuracionSeg = 300,
    [ValidateRange(5, 600)][int]$RampaSeg = 60,
    [ValidateRange(5, 600)][int]$BajadaSeg = 30,
    [switch]$SoloPlan,
    [switch]$Confirmado,
    [string]$NombrePila = 'sicna',
    [string]$Region = 'us-east-2',
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'
$rutaAws = 'C:\Program Files\Amazon\AWSCLIV2'
if ((Test-Path $rutaAws) -and ($env:PATH -notlike "*$rutaAws*")) { $env:PATH = "$env:PATH;$rutaAws" }
. (Join-Path $PSScriptRoot '..\..\..\deploy\aws\scripts\comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region

# ------------------------------------------------------------------ constantes
$Nombre = 'sicna-k6-generador'
$EtiquetaClave = 'sicna:proposito'
$EtiquetaValor = 'prueba-carga'
$VersionK6 = 'v2.4.0'
# SHA-256 de k6-v2.4.0-linux-amd64.tar.gz (publicado en k6-v2.4.0-checksums.txt del release oficial de Grafana).
$Sha256K6 = '5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87'
$ParamAmi = '/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64'
$ScriptK6 = (Resolve-Path (Join-Path $PSScriptRoot '..\k6\carga-2000-usuarios.js')).Path
$ScriptInforme = (Resolve-Path (Join-Path $PSScriptRoot 'informe_carga.py')).Path
$DirResultados = Join-Path (Resolve-Path (Join-Path $PSScriptRoot '..\resultados')).Path 'aws-2000'
# Padre: cuenta registrada por /auth/register con un hijo de BDHIS_PRUEBA verificado por HIS (usuario en
# config/padre-carga-usuario). La cuenta 'usuario' del seed --no-demo no tiene registro de padre: /portal da 403.
$CredencialesSsm = @('usuarios/coordinador', 'usuarios/padre-carga', 'config/padre-carga-usuario', 'usuarios/coordinador-totp')
# Precio on-demand aproximado (USD/h, Linux, us-east-2). Verificar en https://calculator.aws/
$PrecioHora = @{
    'c7i.large' = 0.08925; 'c7i.xlarge' = 0.1785; 'c7i.2xlarge' = 0.357; 'c6i.xlarge' = 0.17; 'c6i.2xlarge' = 0.34
    'm7i.xlarge' = 0.2016; 'm7i.2xlarge' = 0.4032; 'c5.xlarge' = 0.17; 't3.xlarge' = 0.1664; 't3.large' = 0.0832
}
$CpuSoportada = @('c7i.large', 'c7i.xlarge', 'c7i.2xlarge', 'c6i.xlarge', 'c6i.2xlarge', 'm7i.xlarge', 'm7i.2xlarge', 'c5.xlarge', 't3.xlarge', 't3.large')
if ($CpuSoportada -notcontains $TipoInstancia) {
    Write-Aviso "Tipo $TipoInstancia sin precio de referencia (se asume 0,20 USD/h). El AMI es x86_64: usa un tipo Intel/AMD."
}

# ------------------------------------------------------------------ utilidades SSM (asíncronas)
function Send-ComandoSsm {
    param([string]$IdInstancia, [string[]]$Comandos, [int]$TimeoutSeg, [string]$Comentario)
    $tmp = New-ArchivoTemporal '.json'
    try {
        Write-ArchivoSinBom $tmp (ConvertTo-Json @{ commands = @($Comandos); executionTimeout = @([string]$TimeoutSeg) } -Depth 4 -Compress)
        return Invoke-Aws -Argumentos @('ssm', 'send-command', '--instance-ids', $IdInstancia, '--document-name', 'AWS-RunShellScript',
            '--comment', $Comentario, '--timeout-seconds', '120', '--parameters', ('file://' + $tmp.Replace('\', '/')), '--query', 'Command.CommandId') -Texto
    } finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
}

function Get-InvocacionSsm([string]$IdComando, [string]$IdInstancia) {
    $inv = Invoke-Aws -Argumentos @('ssm', 'get-command-invocation', '--command-id', $IdComando, '--instance-id', $IdInstancia) -Json -PermitirFallo
    if ($null -eq $inv) { return @{ Terminado = $false } }
    return @{ Terminado = ($inv.Status -notin @('Pending', 'InProgress', 'Delayed')); Estado = $inv.Status; Salida = $inv.StandardOutputContent; Error = $inv.StandardErrorContent }
}

function Wait-ComandoSsm([string]$IdComando, [string]$IdInstancia, [int]$TimeoutSeg) {
    $limite = (Get-Date).AddSeconds($TimeoutSeg)
    Start-Sleep -Seconds 3
    while ($true) {
        $r = Get-InvocacionSsm $IdComando $IdInstancia
        if ($r.Terminado) { return $r }
        if ((Get-Date) -gt $limite) { return @{ Terminado = $true; Estado = 'TiempoAgotado'; Salida = ''; Error = '' } }
        Start-Sleep -Seconds 5
    }
}

# ------------------------------------------------------------------ muestras de la EC2 de la aplicación
function Get-MuestraContenedores {
    <# Marca de tiempo del host, líneas de acceso /api por backend en [Desde, ahora) y docker stats. No lanza. #>
    param([string]$IdApp, [string]$Desde, [string[]]$Replicas = @('backend-1', 'backend-2'))
    $cmds = @(
        'set -uo pipefail',
        'AHORA=$(date -u +%Y-%m-%dT%H:%M:%SZ)',
        'echo "MARCA=$AHORA"',
        "DESDE_ISO='$Desde'",
        'if [ -n "$DESDE_ISO" ]; then',
        '  DESDE_EPOCH=$(( $(date -d "$DESDE_ISO" +%s) - 5 ))',
        "  for s in $($Replicas -join ' '); do",
        '    id=$(docker ps -q --filter "label=com.docker.compose.service=$s" | head -n 1)',
        '    if [ -z "$id" ]; then echo "CUENTA $s=-1"; continue; fi',
        '    n=$(docker logs --timestamps --since "$DESDE_EPOCH" "$id" 2>&1 | awk -v a="$DESDE_ISO" -v b="$AHORA" ''$1 >= a && $1 < b && /"(GET|POST|PUT|PATCH|DELETE) \/api/'' | wc -l)',
        '    e=$(docker logs --timestamps --since "$DESDE_EPOCH" "$id" 2>&1 | awk -v a="$DESDE_ISO" -v b="$AHORA" ''$1 >= a && $1 < b && /"(GET|POST|PUT|PATCH|DELETE) \/api[^"]*" 5[0-9][0-9]/'' | wc -l)',
        '    echo "CUENTA $s=$n"',
        '    echo "CUENTA5XX $s=$e"',
        '  done',
        'fi',
        'echo "--- docker stats"',
        'docker stats --no-stream --format "{{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}" 2>&1 || true',
        'echo "--- carga: $(cut -d " " -f1-3 /proc/loadavg)"'
    )
    try {
        $id = Send-ComandoSsm -IdInstancia $IdApp -Comandos $cmds -TimeoutSeg 90 -Comentario 'sicna prueba-carga: muestra'
        $r = Wait-ComandoSsm $id $IdApp 150
        if ($r.Estado -ne 'Success') { return @{ Ok = $false; Texto = "muestra fallida ($($r.Estado))" } }
        $marca = $null; $cuentas = @{}; $c5 = @{}
        foreach ($l in ($r.Salida -split "`n")) {
            if ($l -match '^MARCA=(\S+)') { $marca = $Matches[1] }
            elseif ($l -match '^CUENTA (\S+)=(-?\d+)') { $cuentas[$Matches[1]] = [int]$Matches[2] }
            elseif ($l -match '^CUENTA5XX (\S+)=(\d+)') { $c5[$Matches[1]] = [int]$Matches[2] }
        }
        return @{ Ok = ($null -ne $marca); Marca = $marca; Cuentas = $cuentas; Cuentas5xx = $c5; Texto = $r.Salida.TrimEnd() }
    } catch { return @{ Ok = $false; Texto = "muestra fallida: $($_.Exception.Message)" } }
}

# ------------------------------------------------------------------ limpieza
function Remove-RecursosPrueba {
    param([string[]]$IdsInstancia = @(), [string]$IdSg = '', [switch]$Rol)
    $pendientes = New-Object System.Collections.ArrayList
    $ids = @($IdsInstancia | Where-Object { $_ })
    if ($ids.Count) {
        try {
            [void](Invoke-Aws -Argumentos (@('ec2', 'terminate-instances', '--instance-ids') + $ids) -Texto)
            Write-Info "terminando: $($ids -join ', ')"
            [void](Invoke-Aws -Argumentos (@('ec2', 'wait', 'instance-terminated', '--instance-ids') + $ids) -Texto -PermitirFallo)
            Write-Ok "Generador terminado: $($ids -join ', ')"
        } catch { [void]$pendientes.Add("EC2 $($ids -join ', '): aws ec2 terminate-instances --instance-ids $($ids -join ' ') --region $Region") }
    }
    if ($IdSg) {
        $borrado = $false
        for ($i = 0; $i -lt 12 -and -not $borrado; $i++) {
            if ($null -ne (Invoke-Aws -Argumentos @('ec2', 'delete-security-group', '--group-id', $IdSg) -Texto -PermitirFallo)) { $borrado = $true }
            elseif ($script:UltimoErrorAws -match 'InvalidGroup.NotFound') { $borrado = $true }
            else { Start-Sleep -Seconds 10 }
        }
        if ($borrado) { Write-Ok "Grupo de seguridad borrado: $IdSg" }
        else { [void]$pendientes.Add("SG ${IdSg}: aws ec2 delete-security-group --group-id $IdSg --region $Region") }
    }
    if ($Rol) {
        [void](Invoke-Aws -Argumentos @('iam', 'remove-role-from-instance-profile', '--instance-profile-name', $Nombre, '--role-name', $Nombre) -Texto -PermitirFallo)
        [void](Invoke-Aws -Argumentos @('iam', 'delete-instance-profile', '--instance-profile-name', $Nombre) -Texto -PermitirFallo)
        [void](Invoke-Aws -Argumentos @('iam', 'delete-role-policy', '--role-name', $Nombre, '--policy-name', 'sicna-k6-minimo') -Texto -PermitirFallo)
        [void](Invoke-Aws -Argumentos @('iam', 'detach-role-policy', '--role-name', $Nombre, '--policy-arn', 'arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore') -Texto -PermitirFallo)
        [void](Invoke-Aws -Argumentos @('iam', 'delete-role', '--role-name', $Nombre) -Texto -PermitirFallo)
        $quedaRol = Invoke-Aws -Argumentos @('iam', 'get-role', '--role-name', $Nombre, '--query', 'Role.RoleName') -Texto -PermitirFallo
        $quedaPerfil = Invoke-Aws -Argumentos @('iam', 'get-instance-profile', '--instance-profile-name', $Nombre, '--query', 'InstanceProfile.InstanceProfileName') -Texto -PermitirFallo
        if ($quedaRol -or $quedaPerfil) { [void]$pendientes.Add("IAM: rol/perfil '$Nombre' (borrar desde la consola de IAM)") }
        else { Write-Ok "Rol y perfil de instancia '$Nombre' borrados" }
    }
    return , $pendientes
}

function Get-RestosPrevios([string]$IdVpc) {
    $ids = Invoke-Aws -Argumentos @('ec2', 'describe-instances', '--filters', "Name=tag:$EtiquetaClave,Values=$EtiquetaValor",
        'Name=instance-state-name,Values=pending,running,stopping,stopped', '--query', 'Reservations[].Instances[].InstanceId') -Json
    $sg = Invoke-Aws -Argumentos @('ec2', 'describe-security-groups', '--filters', "Name=group-name,Values=$Nombre", "Name=vpc-id,Values=$IdVpc",
        '--query', 'SecurityGroups[0].GroupId') -Texto
    if ($sg -eq 'None') { $sg = '' }
    $rol = Invoke-Aws -Argumentos @('iam', 'get-role', '--role-name', $Nombre, '--query', 'Role.RoleName') -Texto -PermitirFallo
    $perfil = Invoke-Aws -Argumentos @('iam', 'get-instance-profile', '--instance-profile-name', $Nombre, '--query', 'InstanceProfile.InstanceProfileName') -Texto -PermitirFallo
    return @{ Instancias = @($ids | Where-Object { $_ }); Sg = $sg; Rol = [bool]($rol -or $perfil) }
}

# ------------------------------------------------------------------ python para los gráficos
function Resolve-PythonGraficos {
    if ($Python) { return $Python }
    $prueba = 'import matplotlib'
    $venvProyecto = Join-Path $script:DirBack '.venv\Scripts\python.exe'
    if ((Test-Path $venvProyecto) -and (Invoke-Externo -Programa $venvProyecto -Argumentos @('-c', $prueba)).Codigo -eq 0) { return $venvProyecto }
    $venvPropio = Join-Path $env:LOCALAPPDATA 'sicna-k6\venv'
    $pyPropio = Join-Path $venvPropio 'Scripts\python.exe'
    if ((Test-Path $pyPropio) -and (Invoke-Externo -Programa $pyPropio -Argumentos @('-c', $prueba)).Codigo -eq 0) { return $pyPropio }
    # Entorno aislado FUERA del proyecto (no agrega dependencias a srs-back).
    $base = $null
    if (Test-Path $venvProyecto) { $base = (Invoke-Externo -Programa $venvProyecto -Argumentos @('-c', 'import sys;print(sys.base_prefix)')).Salida.Trim() }
    $pyBase = if ($base -and (Test-Path (Join-Path $base 'python.exe'))) { Join-Path $base 'python.exe' } elseif (Test-Comando 'py') { 'py' } else { 'python' }
    Write-Info "Creando entorno de Python para gráficos en $venvPropio (matplotlib)"
    try {
        $r = Invoke-Externo -Programa $pyBase -Argumentos @('-m', 'venv', $venvPropio)
        if ($r.Codigo -eq 0) { $r = Invoke-Externo -Programa $pyPropio -Argumentos @('-m', 'pip', 'install', '-q', 'matplotlib') }
        if ($r.Codigo -eq 0) { return $pyPropio }
    } catch { }
    Write-Aviso 'No se pudo preparar matplotlib: el informe se genera sin PNG'
    if (Test-Path $venvProyecto) { return $venvProyecto }
    return 'python'
}

# ================================================================== PLAN
$etapas = if ($Modo -eq 'directo') { "0 -> $Usuarios VU en $RampaSeg s, $DuracionSeg s sostenidos, bajada $BajadaSeg s" }
else { "escalones 5/12,5/25/50/75/100 % de $Usuarios VU (~9,5 min), 2 min sostenidos al máximo" }
$segPrueba = if ($Modo -eq 'directo') { $RampaSeg + $DuracionSeg + $BajadaSeg + 30 } else { 600 }
$segSostenEquiv = if ($Modo -eq 'directo') { $DuracionSeg + ($RampaSeg + $BajadaSeg) / 2 } else { 380 }
$minutosGenerador = [Math]::Ceiling((420 + $segPrueba + 240) / 60)   # arranque+instalación, prueba, descarga+terminación
$precio = if ($PrecioHora.ContainsKey($TipoInstancia)) { $PrecioHora[$TipoInstancia] } else { 0.20 }
$peticionesEst = [Math]::Round($Usuarios * 0.9 * $segSostenEquiv)   # ~0,9 peticiones/s por usuario virtual (tiempos de "lectura")
$gbEst = [Math]::Round($peticionesEst * 6KB / 1GB, 2)
$costos = @(
    [pscustomobject]@{ concepto = "EC2 $TipoInstancia (~$minutosGenerador min on-demand)"; usd = [Math]::Round($precio * $minutosGenerador / 60, 3) }
    [pscustomobject]@{ concepto = 'EBS gp3 16 GB + IPv4 pública del generador'; usd = [Math]::Round((16 * 0.08 / 730 + 0.005) * $minutosGenerador / 60, 3) }
    [pscustomobject]@{ concepto = "CloudFront: ~$([Math]::Round($peticionesEst / 1000))k solicitudes HTTPS (0,01 USD/10k; 0 si hay capa gratuita)"; usd = [Math]::Round($peticionesEst * 0.01 / 10000, 3) }
    [pscustomobject]@{ concepto = "CloudFront: ~$gbEst GB de salida (0,085 USD/GB; 0 si hay capa gratuita)"; usd = [Math]::Round($gbEst * 0.085, 3) }
    [pscustomobject]@{ concepto = 'ALB: LCU extra durante la prueba (aprox.)'; usd = [Math]::Round(0.008 * 10 * $minutosGenerador / 60, 3) }
    [pscustomobject]@{ concepto = 'SSM Run Command, S3 (resultados ~50 MB), IAM'; usd = 0.01 }
)
$costoTotal = ($costos | Measure-Object -Property usd -Sum).Sum

Write-Paso "Prueba de carga de SICNA en AWS ($Modo, $Usuarios usuarios virtuales)"
$identidad = Test-CredencialesAws
$cuenta = $identidad.Account
$salidas = Get-SalidasPila
if ($null -eq $salidas) { throw "No se encontró la pila '$NombrePila' en $Region." }
if ($salidas['_Estado'] -notmatch '_COMPLETE$' -or $salidas['_Estado'] -match 'ROLLBACK|DELETE') { throw "La pila '$NombrePila' está en estado $($salidas['_Estado'])." }
$url = $salidas['UrlPublica'].TrimEnd('/')
$idApp = $salidas['IdInstancia']
# Réplicas y tipo de la EC2 de la app, tomados de la pila (pilas anteriores a ReplicasBackend = 2 réplicas).
$nReplicas = if ($salidas['ReplicasBackend']) { [int]$salidas['ReplicasBackend'] } else { 2 }
$replicas = @(1..$nReplicas | ForEach-Object { "backend-$_" })
if ($Coordinadores -ge 0) {
    if ($Coordinadores -gt $Usuarios) { throw "-Coordinadores ($Coordinadores) no puede ser mayor que -Usuarios ($Usuarios)" }
    $textoMezcla = "$Coordinadores coordinadores (con MFA TOTP: padrón, catálogo, estadísticas HIS) · $($Usuarios - $Coordinadores) padres (portal y reclamos)"
} else {
    $textoMezcla = '70 % coordinador (con MFA TOTP: padrón, catálogo, estadísticas HIS) · 30 % padre (portal y reclamos)'
}
$tipoApp = Invoke-Aws -Argumentos @('ec2', 'describe-instances', '--instance-ids', $idApp, '--query', 'Reservations[0].Instances[0].InstanceType') -Texto
$replicasTxt = if ($nReplicas -le 3) { $replicas -join ' / ' } else { "$($replicas[0]) .. $($replicas[-1])" }
$bucket = $salidas['BucketRespaldos']
$idSubred = Invoke-Aws -Argumentos @('cloudformation', 'describe-stack-resource', '--stack-name', $NombrePila, '--logical-resource-id', 'SubredPublicaA', '--query', 'StackResourceDetail.PhysicalResourceId') -Texto
$idVpc = Invoke-Aws -Argumentos @('cloudformation', 'describe-stack-resource', '--stack-name', $NombrePila, '--logical-resource-id', 'Vpc', '--query', 'StackResourceDetail.PhysicalResourceId') -Texto
$ami = Invoke-Aws -Argumentos @('ssm', 'get-parameter', '--name', $ParamAmi, '--query', 'Parameter.Value') -Texto
$estadoApp = Invoke-Aws -Argumentos @('ec2', 'describe-instances', '--instance-ids', $idApp, '--query', 'Reservations[0].Instances[0].State.Name') -Texto
$faltan = @($CredencialesSsm | Where-Object { -not (Test-ParametroSsm $_) })
$restos = Get-RestosPrevios $idVpc
$dry = Invoke-Aws -Argumentos @('ec2', 'run-instances', '--dry-run', '--image-id', $ami, '--instance-type', $TipoInstancia, '--subnet-id', $idSubred, '--count', '1') -Texto -PermitirFallo
$dryOk = ($null -eq $dry -and $script:UltimoErrorAws -match 'DryRunOperation')
$api = $null
try { $api = Invoke-WebRequest -Uri "$url/api" -UseBasicParsing -TimeoutSec 20 } catch { }

Write-Host ''
Write-Host '  Destino' -ForegroundColor White
Write-Info "URL pública: $url  (CloudFront -> ALB -> $replicasTxt)"
Write-Info "GET /api: $(if ($api) { "HTTP $($api.StatusCode), X-Instance: $($api.Headers['X-Instance'])" } else { 'sin respuesta' })"
Write-Info "EC2 de la aplicación: $idApp ($tipoApp, $estadoApp) con $nReplicas réplicas del backend"
Write-Host '  Se creará (temporal, etiqueta sicna:proposito=prueba-carga, se borra al terminar)' -ForegroundColor White
Write-Info "Perfil de instancia de la app (pila sicna): AmazonSSMManagedInstanceCore; ssm:GetParameter de"
Write-Info "  $(($CredencialesSsm | ForEach-Object { Get-NombreSsm $_ }) -join ', ')"
Write-Info "  s3:GetObject/PutObject en s3://$bucket/carga/*"
Write-Info "Grupo de seguridad '$Nombre' en $idVpc sin reglas de entrada (salida a Internet)"
Write-Info "EC2 $TipoInstancia, AMI $ami (Amazon Linux 2023), subred $idSubred con IP pública, EBS gp3 16 GB cifrado,"
Write-Info '  IMDSv2, sin SSH, autodestrucción a las 2 h (shutdown -> terminate)'
Write-Info "Objetos en s3://$bucket/carga/<marca>/ (script de k6 y resultados)"
Write-Host '  Prueba' -ForegroundColor White
Write-Info "k6 $VersionK6 (binario oficial, SHA-256 verificado); modo $Modo`: $etapas"
Write-Info "$textoMezcla; umbrales p95 < 2 s y errores < 1 %"
Write-Info "Muestras cada 60 s en $idApp`: líneas de acceso de $($replicas -join '/') (docker logs) y docker stats"
Write-Info "Resultados locales: $DirResultados\<marca>\ (informe.md, reparto.png, reparto-tiempo.png, reporte-k6.html)"
Write-Host '  Comprobaciones' -ForegroundColor White
if ($faltan.Count) { Write-Aviso "Faltan en SSM: $(($faltan | ForEach-Object { Get-NombreSsm $_ }) -join ', ') (ejecuta .\activar-mfa-coordinador.ps1)" }
else { Write-Ok 'Credenciales de prueba y clave TOTP del coordinador presentes en SSM' }
if ($dryOk) { Write-Ok "Permiso para lanzar $TipoInstancia en $Region (dry-run)" } else { Write-Aviso "Dry-run de run-instances falló: $($script:UltimoErrorAws.Trim())" }
if ($restos.Instancias.Count -or $restos.Sg -or $restos.Rol) {
    Write-Aviso "Restos de una corrida anterior (se borrarán antes de empezar): instancias [$($restos.Instancias -join ', ')], SG [$($restos.Sg)], rol/perfil: $($restos.Rol)"
}
if ($estadoApp -ne 'running') { Write-Aviso "La EC2 de la aplicación no está 'running' ($estadoApp): enciéndela con deploy\aws\scripts\encender.ps1" }
Write-Host '  Costo estimado (USD)' -ForegroundColor White
foreach ($c in $costos) { Write-Info ("{0,-82} {1,7:N3}" -f $c.concepto, $c.usd) }
Write-Info ("{0,-82} {1,7:N2}" -f 'TOTAL aproximado de una corrida', $costoTotal)
Write-Info "Duración estimada: ~$minutosGenerador min de generador (~$([Math]::Round($segPrueba / 60, 1)) min de carga)."
Write-Aviso "La app corre en 1 EC2 $tipoApp con $nReplicas réplicas de 1 proceso: con $Usuarios VU se mide dónde se satura."

if ($SoloPlan) { Write-Ok 'Solo plan: no se creó nada.'; return }
if (-not $Confirmado) { Write-Aviso 'No se creó nada. Para ejecutar la prueba agrega -Confirmado.'; return }
if ($faltan.Count) { throw 'Faltan credenciales en SSM: ejecuta primero .\activar-mfa-coordinador.ps1' }
if ($estadoApp -ne 'running') { throw 'La EC2 de la aplicación no está encendida.' }

# ================================================================== EJECUCIÓN
$marca = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
$prefijoS3 = "carga/$marca"
$dirLocal = Join-Path $DirResultados $marca
New-Item -ItemType Directory -Force $dirLocal | Out-Null
$inicioUtc = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ss')
$idGenerador = $null; $idSg = $null; $rolCreado = $false
$muestras = New-Object System.Collections.ArrayList
$tags = @(@{ Key = 'Name'; Value = $Nombre }, @{ Key = $EtiquetaClave; Value = $EtiquetaValor }, @{ Key = 'Proyecto'; Value = 'sicna' })
$tagsCli = ($tags | ForEach-Object { "Key=$($_.Key),Value=$($_.Value)" })
$pendientes = @()
$exito = $false

try {
    if ($restos.Instancias.Count -or $restos.Sg -or $restos.Rol) {
        Write-Paso 'Borrando restos de una corrida anterior'
        $p = Remove-RecursosPrueba -IdsInstancia $restos.Instancias -IdSg $restos.Sg -Rol:$restos.Rol
        if ($p.Count) { throw "No se pudieron borrar restos previos: $($p -join '; ')" }
    }

    Write-Paso '1/7 Subir el script de k6 al bucket'
    [void](Invoke-Aws -Argumentos @('s3', 'cp', $ScriptK6, "s3://$bucket/$prefijoS3/script/carga-2000-usuarios.js", '--only-show-errors') -Texto)
    Write-Ok "s3://$bucket/$prefijoS3/script/carga-2000-usuarios.js"

    Write-Paso "2/7 Perfil de instancia (el de la app) y grupo de seguridad '$Nombre'"
    # En la cuenta del plan gratuito un rol creado aparte no se registraba en SSM (la instancia nunca aparecía
    # en línea). Se reutiliza el perfil de instancia de la EC2 de la app, creado por CloudFormation, que sí funciona:
    # tiene AmazonSSMManagedInstanceCore, lectura de /sicna/* y s3:GetObject/PutObject en carga/* (plantilla sicna.yaml).
    $perfilGenerador = Invoke-Aws -Argumentos @('cloudformation', 'describe-stack-resources', '--stack-name', 'sicna',
        '--query', "StackResources[?ResourceType=='AWS::IAM::InstanceProfile'].PhysicalResourceId | [0]") -Texto
    if (-not $perfilGenerador -or $perfilGenerador -eq 'None') { throw 'No se encontró el perfil de instancia de la pila sicna' }
    $rolCreado = $false
    Write-Ok "Perfil de instancia de la app: $perfilGenerador (no se crea ni se borra)"
    $tagSpec = "ResourceType=security-group,Tags=[" + (($tags | ForEach-Object { "{Key=$($_.Key),Value=$($_.Value)}" }) -join ',') + ']'
    $idSg = Invoke-Aws -Argumentos @('ec2', 'create-security-group', '--group-name', $Nombre, '--description', 'SICNA generador k6 temporal - sin entrada',
        '--vpc-id', $idVpc, '--tag-specifications', $tagSpec, '--query', 'GroupId') -Texto
    Write-Ok "Grupo de seguridad $idSg (sin reglas de entrada)"

    Write-Paso "3/7 Lanzar el generador ($TipoInstancia)"
    $especificacion = @{
        ImageId                           = $ami
        InstanceType                      = $TipoInstancia
        MinCount                          = 1
        MaxCount                          = 1
        IamInstanceProfile                = @{ Name = $perfilGenerador }
        NetworkInterfaces                 = @(@{ DeviceIndex = 0; SubnetId = $idSubred; Groups = @($idSg); AssociatePublicIpAddress = $true; DeleteOnTermination = $true })
        MetadataOptions                   = @{ HttpTokens = 'required'; HttpEndpoint = 'enabled'; HttpPutResponseHopLimit = 1 }
        InstanceInitiatedShutdownBehavior = 'terminate'
        BlockDeviceMappings               = @(@{ DeviceName = '/dev/xvda'; Ebs = @{ VolumeSize = 16; VolumeType = 'gp3'; Encrypted = $true; DeleteOnTermination = $true } })
        TagSpecifications                 = @(
            @{ ResourceType = 'instance'; Tags = $tags }, @{ ResourceType = 'volume'; Tags = $tags }, @{ ResourceType = 'network-interface'; Tags = $tags })
    }
    $tmpE = New-ArchivoTemporal '.json'; $tmpU = New-ArchivoTemporal '.sh'
    try {
        Write-ArchivoSinBom $tmpE (ConvertTo-Json $especificacion -Depth 8 -Compress)
        # Autodestrucción: si este script se interrumpe, el generador se apaga (y termina) a las 2 h.
        Write-ArchivoSinBom $tmpU "#!/bin/bash`nshutdown -h +120 'SICNA: fin del tiempo maximo del generador de carga'`n"
        for ($i = 1; $i -le 12 -and -not $idGenerador; $i++) {
            # El perfil de instancia recién creado tarda unos segundos en propagarse en IAM.
            $idGenerador = Invoke-Aws -Argumentos @('ec2', 'run-instances', '--cli-input-json', ('file://' + $tmpE.Replace('\', '/')),
                '--user-data', ('file://' + $tmpU.Replace('\', '/')), '--query', 'Instances[0].InstanceId') -Texto -PermitirFallo
            if (-not $idGenerador) {
                if ($script:UltimoErrorAws -notmatch 'instance profile|iamInstanceProfile|InvalidParameterValue') { throw "run-instances falló: $($script:UltimoErrorAws.Trim())" }
                Start-Sleep -Seconds 10
            }
        }
        if (-not $idGenerador) { throw "run-instances falló: $($script:UltimoErrorAws.Trim())" }
    } finally { Remove-Item -LiteralPath $tmpE, $tmpU -Force -ErrorAction SilentlyContinue }
    Write-Ok "Generador $idGenerador lanzado; esperando a que esté en línea en SSM"
    [void](Invoke-Aws -Argumentos @('ec2', 'wait', 'instance-running', '--instance-ids', $idGenerador) -Texto)
    Wait-SsmEnLinea $idGenerador 600
    Write-Ok 'Generador en línea (SSM)'

    Write-Paso '4/7 Preparar el generador (límites del sistema e instalación de k6)'
    $prep = @(
        'set -euo pipefail',
        'cloud-init status --wait >/dev/null 2>&1 || true',
        "cat > /etc/sysctl.d/90-k6.conf <<'EOF'",
        'net.ipv4.ip_local_port_range = 1024 65535',
        'net.ipv4.tcp_tw_reuse = 1',
        'net.ipv4.tcp_fin_timeout = 15',
        'net.core.somaxconn = 65535',
        'fs.file-max = 2097152',
        'EOF',
        'sysctl -q --system',
        "cat > /etc/security/limits.d/90-k6.conf <<'EOF'",
        '* soft nofile 1048576',
        '* hard nofile 1048576',
        'root soft nofile 1048576',
        'root hard nofile 1048576',
        'EOF',
        "V='$VersionK6'",
        "SHA='$Sha256K6'",
        'if ! /usr/local/bin/k6 version 2>/dev/null | grep -q "$V"; then',
        '  cd /tmp',
        '  curl -fsSL --retry 5 -o k6.tgz "https://github.com/grafana/k6/releases/download/$V/k6-$V-linux-amd64.tar.gz"',
        '  echo "$SHA  k6.tgz" | sha256sum -c -',
        '  tar -xzf k6.tgz',
        '  install -m 755 "k6-$V-linux-amd64/k6" /usr/local/bin/k6',
        '  rm -rf k6.tgz "k6-$V-linux-amd64"',
        'fi',
        '/usr/local/bin/k6 version',
        'ulimit -n 1048576 && echo "nofile=$(ulimit -n)"',
        'sysctl net.ipv4.ip_local_port_range net.ipv4.tcp_tw_reuse',
        'echo "CPU: $(nproc)  RAM: $(free -m | awk ''/Mem:/ {print $2}'') MB"'
    )
    Invoke-ComandoEc2 -IdInstancia $idGenerador -Comandos $prep -TimeoutSeg 600 -Comentario 'sicna prueba-carga: preparar'

    Write-Paso "5/7 Ejecutar k6 ($Modo, $Usuarios VU) contra $url"
    $dirRemoto = "/opt/k6/$marca"
    $k6 = @(
        'set -euo pipefail',
        'export HOME=/root',
        "R='$Region'; B='$bucket'; P='$prefijoS3'; D='$dirRemoto'",
        'mkdir -p "$D/res" && cd "$D"',
        'aws s3 cp "s3://$B/$P/script/carga-2000-usuarios.js" ./carga.js --region "$R" --only-show-errors',
        'lee() { aws ssm get-parameter --region "$R" --with-decryption --name "$1" --query Parameter.Value --output text; }',
        # Las credenciales se leen AQUÍ (en la instancia) y van a k6 por el entorno, nunca por -e ni por el texto del comando.
        "export STAFF_USER='coordinador'",
        "export GUARDIAN_USER=`"`$(lee '$(Get-NombreSsm 'config/padre-carga-usuario')')`"",
        "export STAFF_PASS=`"`$(lee '$(Get-NombreSsm 'usuarios/coordinador')')`"",
        "export GUARDIAN_PASS=`"`$(lee '$(Get-NombreSsm 'usuarios/padre-carga')')`"",
        "export STAFF_TOTP_SECRET=`"`$(lee '$(Get-NombreSsm 'usuarios/coordinador-totp')')`"",
        'export K6_WEB_DASHBOARD=true K6_WEB_DASHBOARD_HOST=127.0.0.1 K6_WEB_DASHBOARD_EXPORT="$D/res/reporte-k6.html"',
        'ulimit -n 1048576',
        'set +e',
        ("/usr/local/bin/k6 run --quiet --no-color -e BASE_URL='$url' -e MODO='$Modo' -e MAX_VUS='$Usuarios' -e INSTANCIAS='$($replicas -join ',')' " +
            $(if ($Coordinadores -ge 0) { "-e COORDINADORES='$Coordinadores' " } else { '' }) +
            "-e RAMPA_SEG='$RampaSeg' -e DURACION_SEG='$DuracionSeg' -e BAJADA_SEG='$BajadaSeg' -e RESULTS_DIR=`"`$D/res`" " +
            '--system-tags=status,method,name,scenario,group,expected_response --out "csv=$D/res/metricas.csv.gz" ' +
            'carga.js > "$D/res/k6-salida.txt" 2>&1'),
        'rc=$?',
        'set -e',
        'unset STAFF_PASS GUARDIAN_PASS STAFF_TOTP_SECRET',
        'echo "$rc" > "$D/res/codigo-salida.txt"',
        'aws s3 cp "$D/res" "s3://$B/$P/resultados/" --recursive --region "$R" --only-show-errors',
        'echo "k6 termino con codigo $rc (0 = umbrales cumplidos, 99 = algun umbral no se cumplio)"',
        'tail -n 45 "$D/res/k6-salida.txt"'
    )
    $timeoutK6 = $segPrueba + 1800
    $muestra = Get-MuestraContenedores -IdApp $idApp -Desde '' -Replicas $replicas
    [void]$muestras.Add(@{ Hora = (Get-Date).ToUniversalTime().ToString('HH:mm:ss'); M = $muestra })
    $desde = $muestra.Marca
    $idK6 = Send-ComandoSsm -IdInstancia $idGenerador -Comandos $k6 -TimeoutSeg $timeoutK6 -Comentario 'sicna prueba-carga: k6'
    $t0 = Get-Date
    Write-Info "Comando k6: $idK6 (~$([Math]::Round($segPrueba / 60, 1)) min). Muestras de contenedores cada 60 s."
    $fin = $null
    while ($true) {
        Start-Sleep -Seconds 60
        $fin = Get-InvocacionSsm $idK6 $idGenerador
        if (-not $desde) { $m = Get-MuestraContenedores -IdApp $idApp -Desde '' -Replicas $replicas; if ($m.Ok) { $desde = $m.Marca } }
        else {
            $m = Get-MuestraContenedores -IdApp $idApp -Desde $desde -Replicas $replicas
            if ($m.Ok) { $desde = $m.Marca }   # si falla, la siguiente ventana cubre el hueco
        }
        [void]$muestras.Add(@{ Hora = (Get-Date).ToUniversalTime().ToString('HH:mm:ss'); M = $m })
        $txt = if ($m.Ok -and $m.Cuentas.Count) { ($m.Cuentas.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ' } else { $m.Texto.Split("`n")[0] }
        Write-Info ("{0,4:N0} s  ventana de logs: {1}" -f ((Get-Date) - $t0).TotalSeconds, $txt)
        if ($fin.Terminado) { break }
        if (((Get-Date) - $t0).TotalSeconds -gt $timeoutK6 + 300) { throw 'La prueba excedió el tiempo máximo' }
    }
    # Última ventana: el final de la bajada ya está en los logs.
    Start-Sleep -Seconds 5
    $m = Get-MuestraContenedores -IdApp $idApp -Desde $desde -Replicas $replicas
    [void]$muestras.Add(@{ Hora = (Get-Date).ToUniversalTime().ToString('HH:mm:ss'); M = $m })
    if ($fin.Salida) { $fin.Salida.TrimEnd() -split "`n" | ForEach-Object { Write-Info $_ } }
    if ($fin.Estado -ne 'Success') {
        if ($fin.Error) { $fin.Error.TrimEnd() -split "`n" | Select-Object -Last 20 | ForEach-Object { Write-Aviso $_ } }
        Write-Aviso "El comando de k6 terminó con estado $($fin.Estado): se descargará lo que haya llegado al bucket"
    }

    Write-Paso '6/7 Descargar resultados'
    [void](Invoke-Aws -Argumentos @('s3', 'cp', "s3://$bucket/$prefijoS3/resultados/", $dirLocal, '--recursive', '--only-show-errors') -Texto -PermitirFallo)
    $sum = [ordered]@{}; $sum5 = [ordered]@{}; foreach ($k in $replicas) { $sum[$k] = 0; $sum5[$k] = 0 }; $fallidas = 0
    $lineas = New-Object System.Collections.ArrayList
    [void]$lineas.Add("SICNA - muestras de la EC2 de la aplicación ($idApp) durante la prueba $marca")
    [void]$lineas.Add('Cada muestra cuenta las líneas de acceso "GET|POST... /api" de docker logs en la ventana [muestra anterior, esta muestra).')
    [void]$lineas.Add('')
    foreach ($x in $muestras) {
        [void]$lineas.Add("===== $($x.Hora) UTC")
        [void]$lineas.Add($x.M.Texto)
        if ($x.M.Ok) {
            foreach ($k in $replicas) {
                if ($x.M.Cuentas.ContainsKey($k) -and $x.M.Cuentas[$k] -ge 0) { $sum[$k] += $x.M.Cuentas[$k] }
                if ($x.M.Cuentas5xx.ContainsKey($k)) { $sum5[$k] += $x.M.Cuentas5xx[$k] }
            }
        } else { $fallidas++ }
    }
    [void]$lineas.Add('')
    $txtSum = ($replicas | ForEach-Object { "$_=$($sum[$_])" }) -join ' '
    $txt5 = ($replicas | ForEach-Object { "$_=$($sum5[$_])" }) -join ', '
    [void]$lineas.Add("TOTAL $txtSum (5xx: $txt5); muestras fallidas: $fallidas")
    Write-ArchivoSinBom (Join-Path $dirLocal 'contenedores.txt') (($lineas -join "`n") + "`n")
    $nota = "Muestras: $($muestras.Count) ($fallidas fallidas; una muestra fallida no pierde datos, la siguiente ventana la cubre). 5xx registrados: $txt5."
    # Una clave por réplica (backend-1..backend-N) + '5xx', 'replicas' y 'nota' (así lo lee informe_carga.py).
    $jsonCont = [ordered]@{}
    foreach ($k in $replicas) { $jsonCont[$k] = $sum[$k] }
    $jsonCont['5xx'] = $sum5; $jsonCont['replicas'] = $replicas; $jsonCont['nota'] = $nota
    Write-ArchivoSinBom (Join-Path $dirLocal 'contenedores.json') (ConvertTo-Json $jsonCont -Depth 4)
    Write-Ok "Contenedores: $txtSum"

    $plan = [ordered]@{
        titulo       = "$Usuarios usuarios ($Modo) - $marca"
        url          = $url
        arquitectura = "CloudFront (HTTPS) -> ALB (round robin) -> $replicasTxt ($nReplicas réplicas de 1 proceso, Docker, 1 EC2 $tipoApp) -> RDS PostgreSQL + RDS SQL Server (HIS)"
        instancia_app = $tipoApp
        replicas     = $replicas
        modo         = $Modo
        usuarios     = $Usuarios
        mezcla       = $textoMezcla
        etapas       = $etapas
        generador    = "EC2 $TipoInstancia (Amazon Linux 2023, $ami) en $Region, k6 $VersionK6"
        region       = $Region
        inicio_utc   = $inicioUtc
        costos       = @($costos)
    }
    Write-ArchivoSinBom (Join-Path $dirLocal 'plan.json') (ConvertTo-Json $plan -Depth 5)
    $exito = $true
} finally {
    Write-Paso '7/7 Borrar el generador y sus recursos temporales'
    $pendientes = Remove-RecursosPrueba -IdsInstancia @($idGenerador) -IdSg $idSg -Rol:$rolCreado
    if ($pendientes.Count) {
        Write-Aviso 'Quedaron recursos sin borrar (bórralos a mano):'
        $pendientes | ForEach-Object { Write-Aviso "  $_" }
    } else { Write-Ok 'No quedan recursos temporales de la prueba' }
}

if ($exito) {
    Write-Paso 'Informe y gráficos'
    $py = Resolve-PythonGraficos
    $r = Invoke-Externo -Programa $py -Argumentos @('-I', $ScriptInforme, $dirLocal)
    $r.Salida.TrimEnd() -split "`n" | ForEach-Object { Write-Info $_ }
    if ($r.Codigo -ne 0) { Write-Aviso "informe_carga.py falló: $($r.Error.Trim())" }
    $codigo = if (Test-Path (Join-Path $dirLocal 'codigo-salida.txt')) { (Get-Content (Join-Path $dirLocal 'codigo-salida.txt') -Raw).Trim() } else { '?' }
    Write-Ok "Resultados en $dirLocal (código de salida de k6: $codigo)"
    Write-Info "Copia en s3://$bucket/$prefijoS3/"
}
