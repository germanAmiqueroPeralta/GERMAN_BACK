# Funciones comunes de los scripts de despliegue de SICNA en AWS (PowerShell 5.1 o superior).
# Se carga con:  . (Join-Path $PSScriptRoot 'comunes.ps1')
# Reglas: nunca se imprimen secretos; los valores secretos viajan a la CLI de AWS por archivos
# temporales (file://) que se borran enseguida, no por la línea de comandos.

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$script:Region = 'us-east-2'
# La CLI de AWS (Python) en Windows usa la página de códigos de la consola y falla con caracteres como '→'
# que devuelven los comandos SSM. Se fuerza UTF-8 para toda la sesión del script.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$script:Pila = 'sicna'
$script:PrefijoSsm = '/sicna'
$script:DirScripts = $PSScriptRoot
$script:DirAws = Split-Path -Parent $PSScriptRoot
$script:DirBack = (Resolve-Path (Join-Path $script:DirAws '..\..')).Path
$script:DirRaiz = Split-Path -Parent $script:DirBack
$script:DirFront = Join-Path $script:DirRaiz 'srs-front'
$script:Plantilla = Join-Path $script:DirAws 'cloudformation\sicna.yaml'

# Nombres de los parámetros de SSM (contrato specs/008-despliegue-aws/contracts/infra-outputs.md).
$script:Ssm = @{
    JwtSecret       = 'jwt-secret'
    AuditChainKey   = 'audit-chain-key'
    MfaKey          = 'mfa-encryption-key'
    DbAdminPassword = 'db/admin-password'
    DbAppPassword   = 'db/app-password'
    MssqlAdminPass  = 'mssql/admin-password'
    MssqlAppPass    = 'mssql/app-password'
    OrigenSecreto   = 'origin-secret'
    RedisToken      = 'redis/auth-token'
}

function Get-IdsInstancias {
    <# Ids de todas las EC2 de la aplicacion (salida IdInstancias; pilas viejas solo tienen IdInstancia). #>
    param([Parameter(Mandatory)][hashtable]$Salidas)
    if ($Salidas['IdInstancias']) { return @($Salidas['IdInstancias'].Split(',') | Where-Object { $_ }) }
    if ($Salidas['IdInstancia']) { return @($Salidas['IdInstancia']) }
    return @()
}

function Write-Paso([string]$Texto) { Write-Host ''; Write-Host "==> $Texto" -ForegroundColor Cyan }
function Write-Ok([string]$Texto) { Write-Host "  [OK] $Texto" -ForegroundColor Green }
function Write-Aviso([string]$Texto) { Write-Host "  [!] $Texto" -ForegroundColor Yellow }
function Write-Info([string]$Texto) { Write-Host "      $Texto" }

function Set-Contexto {
    param([string]$NombrePila = 'sicna', [string]$Region = 'us-east-2', [string]$PrefijoSsm = '/sicna')
    $script:Pila = $NombrePila
    $script:Region = $Region
    $script:PrefijoSsm = $PrefijoSsm.TrimEnd('/')
}

function Test-Comando([string]$Nombre) {
    return $null -ne (Get-Command $Nombre -ErrorAction SilentlyContinue)
}

function ConvertTo-ArgumentoWindows([string]$Arg) {
    # Reglas de CommandLineToArgvW: comillas si hay espacios/comillas y barras antes de comillas duplicadas.
    if ($Arg -eq '') { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $barras = 0
    foreach ($c in $Arg.ToCharArray()) {
        if ($c -eq '\') { $barras++; continue }
        if ($c -eq '"') {
            [void]$sb.Append('\' * ($barras * 2 + 1)); [void]$sb.Append('"'); $barras = 0; continue
        }
        if ($barras -gt 0) { [void]$sb.Append('\' * $barras); $barras = 0 }
        [void]$sb.Append($c)
    }
    if ($barras -gt 0) { [void]$sb.Append('\' * ($barras * 2)) }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Invoke-Externo {
    <# Ejecuta un programa y devuelve @{ Codigo; Salida; Error } sin mezclar stderr en la salida. #>
    param([Parameter(Mandatory)][string]$Programa, [string[]]$Argumentos = @())
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $ruta = (Get-Command $Programa -ErrorAction Stop).Source
    if ($ruta -match '\.(cmd|bat)$') {
        $psi.FileName = $env:ComSpec
        $psi.Arguments = '/d /s /c "' + (ConvertTo-ArgumentoWindows $ruta) + ' ' + (($Argumentos | ForEach-Object { ConvertTo-ArgumentoWindows $_ }) -join ' ') + '"'
    } else {
        $psi.FileName = $ruta
        $psi.Arguments = ($Argumentos | ForEach-Object { ConvertTo-ArgumentoWindows $_ }) -join ' '
    }
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $p = [System.Diagnostics.Process]::Start($psi)
    $tareaErr = $p.StandardError.ReadToEndAsync()
    $salida = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    return @{ Codigo = $p.ExitCode; Salida = $salida; Error = $tareaErr.Result }
}

function Invoke-Aws {
    <# Llama a la CLI de AWS en la región del contexto. -Json convierte la salida. -PermitirFallo devuelve $null si falla. #>
    param([Parameter(Mandatory)][string[]]$Argumentos, [switch]$Json, [switch]$PermitirFallo, [switch]$Texto)
    $args2 = @($Argumentos) + @('--region', $script:Region)
    if ($Json) { $args2 += @('--output', 'json') } elseif ($Texto) { $args2 += @('--output', 'text') }
    $r = Invoke-Externo -Programa 'aws' -Argumentos $args2
    if ($r.Codigo -ne 0) {
        if ($PermitirFallo) { $script:UltimoErrorAws = $r.Error; return $null }
        throw "Falló 'aws $($Argumentos[0]) $($Argumentos[1])': $($r.Error.Trim())"
    }
    if ($Json) {
        if ([string]::IsNullOrWhiteSpace($r.Salida)) { return $null }
        return $r.Salida | ConvertFrom-Json
    }
    return $r.Salida.Trim()
}

function Invoke-Docker {
    param([Parameter(Mandatory)][string[]]$Argumentos)
    # PowerShell 5.1: con 'Stop', el stderr de un programa (p. ej. el progreso de docker) se vuelve error
    # si la salida esta redirigida. Se decide por el codigo de salida.
    $ErrorActionPreference = 'Continue'
    & docker @Argumentos
    if ($LASTEXITCODE -ne 0) { throw "Falló 'docker $($Argumentos -join ' ')' (código $LASTEXITCODE)" }
}

function New-TextoAleatorio {
    <# Base64 URL-safe sin relleno de N bytes aleatorios (RNGCryptoServiceProvider). #>
    param([int]$Bytes = 48)
    $buf = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf)
    $rng.Dispose()
    return [Convert]::ToBase64String($buf).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function New-ClaveAlfanumerica {
    <# Contraseña alfanumérica (válida para RDS y para la política de SQL Server): mayúscula, minúscula y dígito. #>
    param([int]$Largo = 32)
    $alfabeto = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'.ToCharArray()
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        while ($true) {
            $buf = New-Object byte[] $Largo
            $rng.GetBytes($buf)
            $clave = -join ($buf | ForEach-Object { $alfabeto[$_ % $alfabeto.Length] })
            if ($clave -cmatch '[A-Z]' -and $clave -cmatch '[a-z]' -and $clave -match '[0-9]') { return $clave }
        }
    } finally { $rng.Dispose() }
}

function New-ClaveMfa {
    <# MFA_ENCRYPTION_KEY: 32 bytes en base64 URL-safe (config.py la decodifica con urlsafe_b64decode). #>
    $buf = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf)
    $rng.Dispose()
    return [Convert]::ToBase64String($buf).Replace('+', '-').Replace('/', '_')
}

function Write-ArchivoSinBom([string]$Ruta, [string]$Texto) {
    [System.IO.File]::WriteAllText($Ruta, $Texto, (New-Object System.Text.UTF8Encoding($false)))
}

function New-ArchivoTemporal([string]$Extension = '.tmp') {
    $ruta = Join-Path ([System.IO.Path]::GetTempPath()) ("sicna-" + [guid]::NewGuid().ToString('N') + $Extension)
    return $ruta
}

function Remove-ArchivoSeguro([string]$Ruta) {
    if ($Ruta -and (Test-Path -LiteralPath $Ruta)) {
        try {
            $largo = (Get-Item -LiteralPath $Ruta).Length
            [System.IO.File]::WriteAllBytes($Ruta, (New-Object byte[] ([Math]::Max($largo, 1))))
        } catch { }
        Remove-Item -LiteralPath $Ruta -Force
    }
}

function Get-NombreSsm([string]$Relativo) { return "$($script:PrefijoSsm)/$Relativo" }

function Test-ParametroSsm([string]$Relativo) {
    $r = Invoke-Aws -Argumentos @('ssm', 'get-parameter', '--name', (Get-NombreSsm $Relativo), '--query', 'Parameter.Name') -Texto -PermitirFallo
    return ($null -ne $r)
}

function Get-ParametroSsm([string]$Relativo, [switch]$Descifrar) {
    $a = @('ssm', 'get-parameter', '--name', (Get-NombreSsm $Relativo), '--query', 'Parameter.Value')
    if ($Descifrar) { $a += '--with-decryption' }
    return Invoke-Aws -Argumentos $a -Texto
}

function Set-ParametroSeguro {
    <# Crea un SecureString. Con -SoloSiNoExiste no toca uno existente (p. ej. AUDIT_CHAIN_KEY no se rota). #>
    param([Parameter(Mandatory)][string]$Relativo, [Parameter(Mandatory)][string]$Valor, [switch]$SoloSiNoExiste, [string]$Descripcion = 'SICNA')
    if ($SoloSiNoExiste -and (Test-ParametroSsm $Relativo)) { Write-Info "ya existe: $(Get-NombreSsm $Relativo) (no se cambia)"; return }
    $tmp = New-ArchivoTemporal '.txt'
    try {
        Write-ArchivoSinBom $tmp $Valor
        $uri = 'file://' + $tmp.Replace('\', '/')
        [void](Invoke-Aws -Argumentos @('ssm', 'put-parameter', '--name', (Get-NombreSsm $Relativo), '--type', 'SecureString',
                '--value', $uri, '--overwrite', '--description', $Descripcion) -Texto)
        Write-Info "creado: $(Get-NombreSsm $Relativo) (SecureString)"
    } finally { Remove-ArchivoSeguro $tmp }
}

function Get-SalidasPila {
    $d = Invoke-Aws -Argumentos @('cloudformation', 'describe-stacks', '--stack-name', $script:Pila) -Json -PermitirFallo
    if ($null -eq $d) { return $null }
    $h = @{}
    $pila = $d.Stacks[0]
    if ($pila.PSObject.Properties['Outputs'] -and $pila.Outputs) {
        foreach ($o in $pila.Outputs) { $h[$o.OutputKey] = $o.OutputValue }
    }
    $h['_Estado'] = $pila.StackStatus
    return $h
}

function Wait-SsmEnLinea([string]$IdInstancia, [int]$TimeoutSeg = 900) {
    $limite = (Get-Date).AddSeconds($TimeoutSeg)
    while ((Get-Date) -lt $limite) {
        $r = Invoke-Aws -Argumentos @('ssm', 'describe-instance-information', '--filters', "Key=InstanceIds,Values=$IdInstancia",
            '--query', 'InstanceInformationList[0].PingStatus') -Texto -PermitirFallo
        if ($r -eq 'Online') { return }
        Start-Sleep -Seconds 10
    }
    throw "La instancia $IdInstancia no aparece en línea en SSM tras $TimeoutSeg s"
}

function Invoke-ComandoEc2 {
    <# Ejecuta comandos bash en la EC2 con SSM Run Command y muestra su salida. Falla si el comando falla. #>
    param([Parameter(Mandatory)][string]$IdInstancia, [Parameter(Mandatory)][string[]]$Comandos, [int]$TimeoutSeg = 1800, [string]$Comentario = 'SICNA')
    $params = @{ commands = @($Comandos); executionTimeout = @([string]$TimeoutSeg) }
    $tmp = New-ArchivoTemporal '.json'
    try {
        Write-ArchivoSinBom $tmp (ConvertTo-Json $params -Depth 4 -Compress)
        $id = Invoke-Aws -Argumentos @('ssm', 'send-command', '--instance-ids', $IdInstancia, '--document-name', 'AWS-RunShellScript',
            '--comment', $Comentario, '--parameters', ('file://' + $tmp.Replace('\', '/')), '--query', 'Command.CommandId') -Texto
    } finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
    $limite = (Get-Date).AddSeconds($TimeoutSeg + 120)
    Start-Sleep -Seconds 3
    while ($true) {
        $inv = Invoke-Aws -Argumentos @('ssm', 'get-command-invocation', '--command-id', $id, '--instance-id', $IdInstancia) -Json -PermitirFallo
        if ($null -ne $inv -and $inv.Status -notin @('Pending', 'InProgress', 'Delayed')) { break }
        if ((Get-Date) -gt $limite) { throw "Tiempo de espera agotado en el comando SSM $id" }
        Start-Sleep -Seconds 5
    }
    if ($inv.StandardOutputContent) { $inv.StandardOutputContent.TrimEnd() -split "`n" | ForEach-Object { Write-Info $_ } }
    if ($inv.Status -ne 'Success') {
        if ($inv.StandardErrorContent) { $inv.StandardErrorContent.TrimEnd() -split "`n" | Select-Object -Last 25 | ForEach-Object { Write-Aviso $_ } }
        throw "El comando en la EC2 terminó con estado $($inv.Status) (id $id)"
    }
}

function Invoke-SicnaEc2 {
    <# Sincroniza los archivos de deploy/ desde S3 y ejecuta /opt/sicna/app/bin/sicna.sh <acción>. #>
    param([Parameter(Mandatory)][string]$IdInstancia, [Parameter(Mandatory)][string]$Accion, [string[]]$Argumentos = @(), [int]$TimeoutSeg = 1800)
    $extra = ($Argumentos | ForEach-Object { "'" + $_.Replace("'", '') + "'" }) -join ' '
    $cmds = @(
        'set -euo pipefail',
        'cloud-init status --wait >/dev/null 2>&1 || true',
        '. /etc/sicna.conf',
        'install -d -m 755 /opt/sicna/app',
        'aws s3 sync "s3://$BUCKET/deploy/" /opt/sicna/app/ --region "$REGION" --only-show-errors --delete',
        "bash /opt/sicna/app/bin/sicna.sh $Accion $extra"
    )
    Invoke-ComandoEc2 -IdInstancia $IdInstancia -Comandos $cmds -TimeoutSeg $TimeoutSeg -Comentario "sicna $Accion"
}

function Read-Confirmacion([string]$Pregunta) {
    $r = Read-Host "$Pregunta [S/N]"
    return ($r -match '^\s*[sS]')
}

function Test-CredencialesAws {
    if (-not (Test-Comando 'aws')) {
        throw 'No se encontró la CLI de AWS (aws). Instálala: https://aws.amazon.com/cli/ y ejecuta "aws configure".'
    }
    $id = Invoke-Aws -Argumentos @('sts', 'get-caller-identity') -Json -PermitirFallo
    if ($null -eq $id) { throw "La CLI de AWS no tiene credenciales válidas. Ejecuta 'aws configure' (región us-east-2, la región de origen de la cuenta). Detalle: $script:UltimoErrorAws" }
    return $id
}

# Tipos de EC2 x86_64 que el plan gratuito de la cuenta deja lanzar en us-east-2 (mismos AllowedValues que
# TipoInstanciaApp en sicna.yaml). Precio on-demand Linux en us-east-2 (API de precios de AWS, 2026-11-30).
# MaxReplicas: lo que cabe en la RAM con los límites que calcula sicna.sh (>= 256 MB por réplica).
$script:TiposInstanciaApp = [ordered]@{
    't3.micro'       = @{ UsdHora = 0.0104; Ram = '1 GB'; Vcpu = 2; Rafaga = $true; MaxReplicas = 2 }
    't3.small'       = @{ UsdHora = 0.0208; Ram = '2 GB'; Vcpu = 2; Rafaga = $true; MaxReplicas = 2 }
    't8i.micro'      = @{ UsdHora = 0.01248; Ram = '1 GB'; Vcpu = 2; Rafaga = $true; MaxReplicas = 2 }
    't8i.small'      = @{ UsdHora = 0.02496; Ram = '2 GB'; Vcpu = 2; Rafaga = $true; MaxReplicas = 2 }
    'c7i-flex.large' = @{ UsdHora = 0.08479; Ram = '4 GB'; Vcpu = 2; Rafaga = $false; MaxReplicas = 4 }
    'm7i-flex.large' = @{ UsdHora = 0.09576; Ram = '8 GB'; Vcpu = 2; Rafaga = $false; MaxReplicas = 6 }
}

function Get-EstimacionCostos {
    # Precios on-demand aproximados de us-east-1/us-east-2 (iguales en estos servicios) (USD, 730 h/mes). Verificar en https://calculator.aws/
    param([string]$TipoInstancia = 't3.small', [ValidateRange(1, 3)][int]$CantidadServidores = 3, [bool]$ReplicaLectura = $true)
    if (-not $script:TiposInstanciaApp.Contains($TipoInstancia)) { throw "Tipo de instancia no soportado: $TipoInstancia (válidos: $($script:TiposInstanciaApp.Keys -join ', '))" }
    $t = $script:TiposInstanciaApp[$TipoInstancia]
    $n = $CantidadServidores
    $cpu = if ($t.Rafaga) { 'CPU standard' } else { 'flex, sin créditos de CPU' }
    $filaReplica = if ($ReplicaLectura) { [pscustomobject]@{ Recurso = 'RDS PostgreSQL réplica de lectura db.t4g.micro + 20 GB gp3'; UsdMes = 14.00 } }
    return @(
        [pscustomobject]@{ Recurso = "$n x EC2 $TipoInstancia ($($t.Vcpu) vCPU, $($t.Ram), Linux, $cpu)"; UsdMes = [Math]::Round($n * $t.UsdHora * 730, 2) }
        [pscustomobject]@{ Recurso = "$n x EBS gp3 20 GB (EC2)"; UsdMes = [Math]::Round($n * 1.60, 2) }
        [pscustomobject]@{ Recurso = 'ElastiCache Redis cache.t4g.micro (1 nodo, 0,016/h)'; UsdMes = 11.68 }
        [pscustomobject]@{ Recurso = 'RDS PostgreSQL db.t4g.micro + 20 GB gp3'; UsdMes = 14.00 }
        if ($filaReplica) { $filaReplica }
        [pscustomobject]@{ Recurso = 'RDS SQL Server Express db.t3.micro + 20 GB gp3 (aprox.)'; UsdMes = 19.00 }
        [pscustomobject]@{ Recurso = 'Application Load Balancer (hora + LCU mínimas)'; UsdMes = 18.00 }
        [pscustomobject]@{ Recurso = "IPv4 públicas ($n EC2 + 2 del ALB) a 0,005/h"; UsdMes = [Math]::Round(($n + 2) * 0.005 * 730, 2) }
        [pscustomobject]@{ Recurso = 'CloudFront (capa gratuita: 1 TB y 10 M solicitudes)'; UsdMes = 0.00 }
        [pscustomobject]@{ Recurso = 'ECR (~1 GB), S3, SSM estándar, CloudWatch básico'; UsdMes = 0.50 }
    )
}
