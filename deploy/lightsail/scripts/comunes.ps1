# Funciones comunes de los scripts de despliegue de SICNA en Amazon Lightsail (PowerShell 5.1 o superior).
# Se carga con:  . (Join-Path $PSScriptRoot 'comunes.ps1')
# Basado en deploy/aws/scripts/comunes.ps1 (mismas reglas): nunca se imprimen secretos; los valores
# secretos viajan a la CLI de AWS por archivos temporales (--cli-input-json file://) que se borran
# enseguida, y a la instancia por scp a una carpeta 0700 que se vacía al terminar.

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$script:Region = 'us-east-1'
$script:Proyecto = 'sicna'
# Nombres del contrato specs/008-despliegue-aws/contracts/infra-outputs.md
$script:Nombres = @{
    Instancia    = 'sicna-app'
    BaseDatos    = 'sicna-pg'
    Distribucion = 'sicna-cdn'
    Llave        = 'sicna-llave'
    IpEstatica   = 'sicna-ip'
}
$script:UsuarioSsh = 'ubuntu'          # blueprint ubuntu_24_04
$script:DbAdminUser = 'sicna_owner'    # usuario maestro de sicna-pg (dueño del esquema)
$script:DbNombre = 'sicna'

$script:DirScripts = $PSScriptRoot
$script:DirLightsail = Split-Path -Parent $PSScriptRoot
$script:DirBack = (Resolve-Path (Join-Path $script:DirLightsail '..\..')).Path
$script:DirRaiz = Split-Path -Parent $script:DirBack
$script:DirFront = Join-Path $script:DirRaiz 'srs-front'
$script:DirCompose = Join-Path $script:DirLightsail 'compose'
$script:DirToolsAws = Join-Path $script:DirBack 'deploy\aws\compose\tools'
$script:DirSecretos = Join-Path $script:DirLightsail '.secretos'
$script:ArchivoSecretos = Join-Path $script:DirSecretos 'secretos.env'
$script:ArchivoLlave = Join-Path $script:DirSecretos 'sicna-llave.pem'
$script:ArchivoUsuarios = Join-Path $script:DirSecretos 'usuarios.txt'
$script:ArchivoDespliegue = Join-Path $script:DirSecretos 'despliegue.json'

function Write-Paso([string]$Texto) { Write-Host ''; Write-Host "==> $Texto" -ForegroundColor Cyan }
function Write-Ok([string]$Texto) { Write-Host "  [OK] $Texto" -ForegroundColor Green }
function Write-Aviso([string]$Texto) { Write-Host "  [!] $Texto" -ForegroundColor Yellow }
function Write-Info([string]$Texto) { Write-Host "      $Texto" }

function Set-Contexto { param([string]$Region = 'us-east-1') $script:Region = $Region }

function Test-Comando([string]$Nombre) { return $null -ne (Get-Command $Nombre -ErrorAction SilentlyContinue) }

function Get-RutaAws {
    <# La CLI v2 suele no estar en el PATH de una sesión nueva: se busca en su carpeta de instalación. #>
    $c = Get-Command 'aws' -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($r in @("$env:ProgramFiles\Amazon\AWSCLIV2\aws.exe", "${env:ProgramFiles(x86)}\Amazon\AWSCLIV2\aws.exe", "$env:LOCALAPPDATA\Programs\Amazon\AWSCLIV2\aws.exe")) {
        if ($r -and (Test-Path -LiteralPath $r)) { return $r }
    }
    throw 'No se encontró la CLI de AWS v2 (aws.exe). Instálala: https://awscli.amazonaws.com/AWSCLIV2.msi y ejecuta "aws configure".'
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
    $psi.RedirectStandardInput = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $p = [System.Diagnostics.Process]::Start($psi)
    $p.StandardInput.Close()
    $tareaErr = $p.StandardError.ReadToEndAsync()
    $salida = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    return @{ Codigo = $p.ExitCode; Salida = $salida; Error = $tareaErr.Result }
}

function Invoke-Aws {
    <# Llama a la CLI de AWS en la región del contexto. -Json convierte la salida. -PermitirFallo devuelve $null si falla. #>
    param([Parameter(Mandatory)][string[]]$Argumentos, [switch]$Json, [switch]$PermitirFallo, [switch]$Texto)
    if (-not $script:Aws) { $script:Aws = Get-RutaAws }
    $args2 = @($Argumentos) + @('--region', $script:Region, '--no-cli-pager')
    if ($Json) { $args2 += @('--output', 'json') } elseif ($Texto) { $args2 += @('--output', 'text') }
    $r = Invoke-Externo -Programa $script:Aws -Argumentos $args2
    if ($r.Codigo -ne 0) {
        $script:UltimoErrorAws = $r.Error.Trim()
        if ($PermitirFallo) { return $null }
        throw "Falló 'aws $($Argumentos[0]) $($Argumentos[1])': $($r.Error.Trim())"
    }
    if ($Json) {
        if ([string]::IsNullOrWhiteSpace($r.Salida)) { return $null }
        return $r.Salida | ConvertFrom-Json
    }
    return $r.Salida.Trim()
}

function Invoke-AwsJsonEntrada {
    <# Llama a 'aws lightsail <op>' con --cli-input-json desde un archivo temporal (para no poner secretos ni JSON en la línea de comandos). #>
    param([Parameter(Mandatory)][string]$Operacion, [Parameter(Mandatory)][hashtable]$Entrada)
    $tmp = New-ArchivoTemporal '.json'
    try {
        Write-ArchivoSinBom $tmp (ConvertTo-Json $Entrada -Depth 8 -Compress)
        return Invoke-Aws -Argumentos @('lightsail', $Operacion, '--cli-input-json', ('file://' + $tmp.Replace('\', '/'))) -Json
    } finally { Remove-ArchivoSeguro $tmp }
}

function Invoke-Docker {
    param([Parameter(Mandatory)][string[]]$Argumentos)
    # PowerShell 5.1: con 'Stop', el stderr de un programa (p. ej. el progreso de docker) se vuelve error
    # si la salida está redirigida. Se decide por el código de salida.
    $ErrorActionPreference = 'Continue'
    & docker @Argumentos
    if ($LASTEXITCODE -ne 0) { throw "Falló 'docker $($Argumentos -join ' ')' (código $LASTEXITCODE)" }
}

# ------------------------------------------------------------------ Secretos locales
function New-TextoAleatorio {
    <# Base64 URL-safe sin relleno de N bytes aleatorios. #>
    param([int]$Bytes = 48)
    $buf = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($buf)
    $rng.Dispose()
    return [Convert]::ToBase64String($buf).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function New-ClaveAlfanumerica {
    <# Contraseña alfanumérica (válida para Lightsail y para la política de SQL Server): mayúscula, minúscula y dígito. #>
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

function Write-ArchivoLf([string]$Ruta, [string[]]$Lineas) {
    <# Archivo para Linux: UTF-8 sin BOM y saltos LF. #>
    Write-ArchivoSinBom $Ruta ((($Lineas | ForEach-Object { $_ }) -join "`n") + "`n")
}

function New-ArchivoTemporal([string]$Extension = '.tmp') {
    return (Join-Path ([System.IO.Path]::GetTempPath()) ("sicna-" + [guid]::NewGuid().ToString('N') + $Extension))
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

function Set-AclSoloUsuario([string]$Ruta, [string]$Permiso = 'F', [switch]$Carpeta) {
    <# Quita la herencia y deja acceso solo al usuario actual (OpenSSH exige esto para la llave privada). #>
    $usuario = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $concesion = if ($Carpeta) { "${usuario}:(OI)(CI)$Permiso" } else { "${usuario}:$Permiso" }
    $r = Invoke-Externo -Programa 'icacls' -Argumentos @($Ruta, '/inheritance:r', '/grant:r', $concesion)
    if ($r.Codigo -ne 0) { throw "icacls falló sobre ${Ruta}: $($r.Salida) $($r.Error)" }
}

function Initialize-DirSecretos {
    if (-not (Test-Path -LiteralPath $script:DirSecretos)) {
        New-Item -ItemType Directory -Path $script:DirSecretos | Out-Null
        Set-AclSoloUsuario $script:DirSecretos 'F' -Carpeta
    }
}

function Read-ArchivoEnv([string]$Ruta) {
    $h = @{}
    if (-not (Test-Path -LiteralPath $Ruta)) { return $h }
    foreach ($l in [System.IO.File]::ReadAllLines($Ruta)) { if ($l -match '^([A-Z_]+)=(.*)$') { $h[$Matches[1]] = $Matches[2] } }
    return $h
}

function Get-Secretos {
    <# Lee .secretos/secretos.env y genera SOLO los que falten (nunca rota: AUDIT_CHAIN_KEY no se puede cambiar). #>
    Initialize-DirSecretos
    $s = Read-ArchivoEnv $script:ArchivoSecretos
    $generadores = [ordered]@{
        JWT_SECRET         = { New-TextoAleatorio 48 }
        AUDIT_CHAIN_KEY    = { New-TextoAleatorio 48 }
        MFA_ENCRYPTION_KEY = { New-ClaveMfa }
        DB_ADMIN_PASSWORD  = { New-ClaveAlfanumerica 32 }
        DB_PASSWORD        = { New-ClaveAlfanumerica 32 }
        MSSQL_SA_PASSWORD  = { New-ClaveAlfanumerica 32 }
        MSSQL_PASSWORD     = { New-ClaveAlfanumerica 32 }
    }
    $nuevos = @()
    foreach ($k in $generadores.Keys) {
        if (-not $s.ContainsKey($k) -or -not $s[$k]) { $s[$k] = & $generadores[$k]; $nuevos += $k }
    }
    if ($nuevos.Count -gt 0) {
        Write-ArchivoLf $script:ArchivoSecretos @($generadores.Keys | ForEach-Object { "$_=$($s[$_])" })
        Write-Info "secretos generados (no se muestran): $($nuevos -join ', ')"
    } else { Write-Info 'se reutilizan los secretos de .secretos\secretos.env (no se rotan)' }
    return $s
}

function Get-EstadoDespliegue {
    if (Test-Path -LiteralPath $script:ArchivoDespliegue) { return (Get-Content -LiteralPath $script:ArchivoDespliegue -Raw | ConvertFrom-Json) }
    return $null
}
function Save-EstadoDespliegue($Datos) { Write-ArchivoSinBom $script:ArchivoDespliegue (ConvertTo-Json $Datos -Depth 4) }

# ------------------------------------------------------------------ Lectura de recursos de Lightsail
function Test-NoExiste([string]$Mensaje) { return ($Mensaje -match 'NotFoundException|does not exist|DoesNotExist') }

function Get-RecursoLs {
    <# get-<tipo> de Lightsail; $null si no existe; lanza si es otro error (p. ej. permisos). #>
    param([Parameter(Mandatory)][string]$Operacion, [Parameter(Mandatory)][string]$Parametro, [Parameter(Mandatory)][string]$Nombre, [Parameter(Mandatory)][string]$Propiedad)
    $r = Invoke-Aws -Argumentos @('lightsail', $Operacion, $Parametro, $Nombre) -Json -PermitirFallo
    if ($null -eq $r) {
        if (Test-NoExiste $script:UltimoErrorAws) { return $null }
        throw "Falló 'aws lightsail $Operacion': $script:UltimoErrorAws"
    }
    return $r.$Propiedad
}

function Get-Instancia { return Get-RecursoLs 'get-instance' '--instance-name' $script:Nombres.Instancia 'instance' }
function Get-BaseDatos { return Get-RecursoLs 'get-relational-database' '--relational-database-name' $script:Nombres.BaseDatos 'relationalDatabase' }
function Get-IpEstatica { return Get-RecursoLs 'get-static-ip' '--static-ip-name' $script:Nombres.IpEstatica 'staticIp' }
function Get-LlaveRemota { return Get-RecursoLs 'get-key-pair' '--key-pair-name' $script:Nombres.Llave 'keyPair' }
function Get-Distribucion {
    $r = Invoke-Aws -Argumentos @('lightsail', 'get-distributions', '--distribution-name', $script:Nombres.Distribucion) -Json -PermitirFallo
    if ($null -eq $r) {
        if (Test-NoExiste $script:UltimoErrorAws) { return $null }
        throw "Falló 'aws lightsail get-distributions': $script:UltimoErrorAws"
    }
    if ($r.distributions -and @($r.distributions).Count -gt 0) { return @($r.distributions)[0] }
    return $null
}

function Wait-Condicion {
    <# Consulta cada $IntervaloSeg hasta que el bloque devuelva $true o se agote el tiempo. #>
    param([Parameter(Mandatory)][string]$Descripcion, [Parameter(Mandatory)][scriptblock]$Condicion, [int]$TimeoutSeg = 1200, [int]$IntervaloSeg = 15)
    $inicio = Get-Date
    $ultimo = ''
    while ($true) {
        $r = & $Condicion
        if ($r -eq $true) { Write-Ok "$Descripcion ($([int]((Get-Date) - $inicio).TotalSeconds) s)"; return }
        if ($script:EstadoEspera -and $script:EstadoEspera -ne $ultimo) { Write-Info "$Descripcion... estado: $script:EstadoEspera"; $ultimo = $script:EstadoEspera }
        if (((Get-Date) - $inicio).TotalSeconds -gt $TimeoutSeg) { throw "Tiempo de espera agotado ($TimeoutSeg s): $Descripcion (último estado: $script:EstadoEspera)" }
        Start-Sleep -Seconds $IntervaloSeg
    }
}

function Test-CredencialesAws {
    $script:Aws = Get-RutaAws
    $id = Invoke-Aws -Argumentos @('sts', 'get-caller-identity') -Json -PermitirFallo
    if ($null -eq $id) { throw "La CLI de AWS no tiene credenciales válidas. Ejecuta 'aws configure' (región us-east-1). Detalle: $script:UltimoErrorAws" }
    return $id
}

function Get-IpPublicaLocal {
    <# IP pública de quien despliega (para abrir el puerto 22 solo a ella). #>
    $ip = (Invoke-WebRequest -Uri 'https://checkip.amazonaws.com' -UseBasicParsing -TimeoutSec 15).Content.Trim()
    if ($ip -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { throw "No se pudo detectar la IP pública ($ip)" }
    return $ip
}

function Set-FirewallInstancia {
    <# Reemplaza TODAS las reglas: 80/TCP abierto (el borde exige rangos de CloudFront), 22/TCP solo desde $IpSsh/32, nada más (443 cerrado). #>
    param([Parameter(Mandatory)][string]$IpSsh)
    $entrada = @{
        instanceName = $script:Nombres.Instancia
        portInfos    = @(
            @{ fromPort = 80; toPort = 80; protocol = 'tcp'; cidrs = @('0.0.0.0/0') },
            @{ fromPort = 22; toPort = 22; protocol = 'tcp'; cidrs = @("$IpSsh/32") }
        )
    }
    [void](Invoke-AwsJsonEntrada 'put-instance-public-ports' $entrada)
    Write-Ok "Firewall de $($script:Nombres.Instancia): 80/TCP abierto, 22/TCP solo $IpSsh/32, 443 cerrado"
}

# ------------------------------------------------------------------ Plan y precios (solo lectura)
function Get-Plan {
    <# Precios reales de get-bundles / get-relational-database-bundles / get-distribution-bundles. #>
    param([string]$BundleInstancia = 'medium_3_0', [string]$BundleBase = 'micro_2_0', [string]$BundleDistribucion = 'small_1_0')
    $bi = @((Invoke-Aws -Argumentos @('lightsail', 'get-bundles', '--include-inactive') -Json).bundles | Where-Object { $_.bundleId -eq $BundleInstancia })
    if ($bi.Count -eq 0) { throw "No existe el bundle de instancia '$BundleInstancia' (aws lightsail get-bundles)" }
    $bd = @((Invoke-Aws -Argumentos @('lightsail', 'get-relational-database-bundles', '--include-inactive') -Json).bundles | Where-Object { $_.bundleId -eq $BundleBase })
    if ($bd.Count -eq 0) { throw "No existe el bundle de base de datos '$BundleBase' (aws lightsail get-relational-database-bundles)" }
    $bc = @((Invoke-Aws -Argumentos @('lightsail', 'get-distribution-bundles') -Json).bundles | Where-Object { $_.bundleId -eq $BundleDistribucion })
    if ($bc.Count -eq 0) { throw "No existe el bundle de distribución '$BundleDistribucion' (aws lightsail get-distribution-bundles)" }
    $i = $bi[0]; $d = $bd[0]; $c = $bc[0]
    return @(
        [pscustomobject]@{ Recurso = "Instancia $($script:Nombres.Instancia) (Ubuntu 24.04)"; Bundle = $i.bundleId; Detalle = "$($i.ramSizeInGb) GB RAM, $($i.cpuCount) vCPU, $($i.diskSizeInGb) GB SSD, $($i.transferPerMonthInGb) GB transf."; UsdMes = [double]$i.price }
        [pscustomobject]@{ Recurso = "PostgreSQL administrado $($script:Nombres.BaseDatos) (privado)"; Bundle = $d.bundleId; Detalle = "$($d.ramSizeInGb) GB RAM, $($d.diskSizeInGb) GB, postgres_18"; UsdMes = [double]$d.price }
        [pscustomobject]@{ Recurso = "Distribución $($script:Nombres.Distribucion) (CloudFront, HTTPS)"; Bundle = $c.bundleId; Detalle = "$($c.transferPerMonthInGb) GB/mes de transferencia"; UsdMes = [double]$c.price }
        [pscustomobject]@{ Recurso = "IP estática $($script:Nombres.IpEstatica)"; Bundle = '-'; Detalle = 'gratis mientras está asociada a la instancia'; UsdMes = 0.0 }
        [pscustomobject]@{ Recurso = "Par de llaves SSH $($script:Nombres.Llave)"; Bundle = '-'; Detalle = 'sin costo'; UsdMes = 0.0 }
    )
}

function Show-Plan($Plan) {
    $Plan | Format-Table @{ Label = 'Recurso'; Expression = { $_.Recurso } }, @{ Label = 'Bundle'; Expression = { $_.Bundle } },
    @{ Label = 'Detalle'; Expression = { $_.Detalle } }, @{ Label = 'USD/mes'; Expression = { '{0,7:N2}' -f $_.UsdMes }; Align = 'Right' } -AutoSize |
        Out-String -Width 220 | Write-Host
    $total = ($Plan | Measure-Object -Property UsdMes -Sum).Sum
    # Lightsail cobra por hora: precio mensual / 730 h.
    $dia = $total * 24 / 730
    Write-Host ("  Total: US$ {0:N2} al mes  |  US$ {1:N2} por día  |  US$ {2:N4} por hora" -f $total, $dia, ($total / 730)) -ForegroundColor Yellow
    Write-Info ("Con US$ 100 de créditos alcanza para ~{0:N0} días encendido 24/7." -f (100 / $dia))
    Write-Info 'Detener la instancia NO reduce el cobro: Lightsail cobra las instancias encendidas y detenidas.'
    Write-Info 'Para dejar de gastar hay que borrar (borrar.ps1).'
    return $total
}

# ------------------------------------------------------------------ Rangos de CloudFront
function Get-RangosCloudFront {
    <# CLOUDFRONT_ORIGIN_FACING de ip-ranges.json (lista pública de AWS); respaldo: list-cloudfront-ips. #>
    try {
        $j = Invoke-RestMethod -Uri 'https://ip-ranges.amazonaws.com/ip-ranges.json' -UseBasicParsing -TimeoutSec 30
        $v4 = @($j.prefixes | Where-Object { $_.service -eq 'CLOUDFRONT_ORIGIN_FACING' } | ForEach-Object { $_.ip_prefix } | Sort-Object -Unique)
        $v6 = @($j.ipv6_prefixes | Where-Object { $_.service -eq 'CLOUDFRONT_ORIGIN_FACING' } | ForEach-Object { $_.ipv6_prefix } | Sort-Object -Unique)
        $fuente = "ip-ranges.json (syncToken $($j.syncToken))"
    } catch {
        Write-Aviso "ip-ranges.json no respondió ($($_.Exception.Message)); se usa list-cloudfront-ips"
        $l = Invoke-RestMethod -Uri 'https://d7uri8nf7uskq.cloudfront.net/tools/list-cloudfront-ips' -UseBasicParsing -TimeoutSec 30
        $v4 = @(@($l.CLOUDFRONT_GLOBAL_IP_LIST) + @($l.CLOUDFRONT_REGIONAL_EDGE_IP_LIST) | Sort-Object -Unique)
        $v6 = @()
        $fuente = 'list-cloudfront-ips'
    }
    $todos = @($v4 + $v6 | Where-Object { $_ -match '^[0-9a-fA-F:.]+/\d{1,3}$' })
    if ($v4.Count -lt 10) { throw "Lista de rangos de CloudFront sospechosamente corta ($($v4.Count))" }
    return [pscustomobject]@{ Rangos = $todos; V4 = $v4.Count; V6 = $v6.Count; Fuente = $fuente }
}

function Write-ArchivosRangos {
    <# Genera rangos/proxies-confiables.caddy y rangos/solo-cloudfront.caddy (los importa Caddyfile.borde). #>
    param([Parameter(Mandatory)][string]$Directorio, [Parameter(Mandatory)][string[]]$Rangos, [string]$Fuente = '')
    if (-not (Test-Path -LiteralPath $Directorio)) { New-Item -ItemType Directory -Path $Directorio | Out-Null }
    $lista = $Rangos -join ' '
    $fecha = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    Write-ArchivoLf (Join-Path $Directorio 'proxies-confiables.caddy') @(
        "# Generado por SICNA ($fecha) desde $Fuente. No editar a mano.",
        "trusted_proxies static $lista")
    Write-ArchivoLf (Join-Path $Directorio 'solo-cloudfront.caddy') @(
        "# Generado por SICNA ($fecha) desde $Fuente. No editar a mano.",
        '# 403 a todo par TCP que no sea CloudFront (FR-021); 127.0.0.1/::1 = health check del contenedor.',
        "@no_cloudfront not remote_ip $lista 127.0.0.1/32 ::1/128")
}

# ------------------------------------------------------------------ SSH / SCP (OpenSSH de Windows)
function Get-ArchivoKnownHosts {
    # La ruta del proyecto tiene espacios y ssh -o no los admite sin comillas: se guarda en el perfil.
    $dir = Join-Path $env:USERPROFILE '.ssh'
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    return (Join-Path $dir 'sicna_lightsail_known_hosts')
}

function Get-OpcionesSsh {
    $kh = (Get-ArchivoKnownHosts).Replace('\', '/')
    if ($kh -match '\s') { throw "La ruta de known_hosts tiene espacios: $kh" }
    return @('-i', $script:ArchivoLlave, '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new', '-o', "UserKnownHostsFile=$kh",
        '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=30', '-o', 'LogLevel=ERROR')
}

function Start-ProcesoSsh {
    <# Inicia ssh.exe con el script por la entrada estándar ("bash -s"): evita el paso de comillas de
       PowerShell 5.1 a programas nativos y no deja comandos en la línea de comandos. #>
    param([Parameter(Mandatory)][string]$Ip, [Parameter(Mandatory)][string]$Comando)
    $a = (Get-OpcionesSsh) + @("$($script:UsuarioSsh)@$Ip", 'bash -s')
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = (Get-Command 'ssh.exe' -ErrorAction Stop).Source
    $psi.Arguments = ($a | ForEach-Object { ConvertTo-ArgumentoWindows $_ }) -join ' '
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $p = [System.Diagnostics.Process]::Start($psi)
    $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes((($Comando -replace "`r", '') + "`n"))
    $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
    $p.StandardInput.Close()
    return $p
}

function Invoke-Ssh {
    <# Ejecuta un script bash en la instancia mostrando su salida línea a línea. Lanza si termina con código distinto de 0. #>
    param([Parameter(Mandatory)][string]$Ip, [Parameter(Mandatory)][string]$Comando, [switch]$PermitirFallo, [switch]$Silencioso)
    $p = Start-ProcesoSsh -Ip $Ip -Comando $Comando
    $tareaErr = $p.StandardError.ReadToEndAsync()
    while ($null -ne ($linea = $p.StandardOutput.ReadLine())) { if (-not $Silencioso) { Write-Info $linea } }
    $p.WaitForExit()
    $err = $tareaErr.Result
    $codigo = $p.ExitCode
    if ($codigo -ne 0 -and -not $PermitirFallo) {
        ($err.TrimEnd() -split "`r?`n") | Select-Object -Last 30 | ForEach-Object { if ($_) { Write-Aviso $_ } }
        throw "El comando remoto falló (código $codigo): $(($Comando -split "`n")[0])"
    }
    if ($err.Trim() -and -not $Silencioso -and $codigo -eq 0) { ($err.TrimEnd() -split "`r?`n") | Select-Object -Last 15 | ForEach-Object { if ($_) { Write-Info $_ } } }
    return $codigo
}

function Invoke-SshCapturado {
    <# Ejecuta un script y DEVUELVE su salida sin mostrarla (para leer archivos con secretos). #>
    param([Parameter(Mandatory)][string]$Ip, [Parameter(Mandatory)][string]$Comando)
    $p = Start-ProcesoSsh -Ip $Ip -Comando $Comando
    $tareaErr = $p.StandardError.ReadToEndAsync()
    $salida = $p.StandardOutput.ReadToEnd()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0) { throw "El comando remoto falló (código $($p.ExitCode)): $($tareaErr.Result.Trim())" }
    return $salida
}

function Copy-Scp {
    <# Copia archivos locales a la instancia (destino remoto absoluto). #>
    param([Parameter(Mandatory)][string]$Ip, [Parameter(Mandatory)][string[]]$Origen, [Parameter(Mandatory)][string]$Destino, [switch]$Recursivo)
    $a = (Get-OpcionesSsh) + @('-q')
    if ($Recursivo) { $a += '-r' }
    $a += $Origen
    $a += "$($script:UsuarioSsh)@${Ip}:$Destino"
    $r = Invoke-Externo -Programa 'scp.exe' -Argumentos $a
    if ($r.Codigo -ne 0) { throw "scp falló hacia ${Destino}: $($r.Error.Trim())" }
}

function Test-SshListo([string]$Ip) {
    try { $s = Invoke-SshCapturado -Ip $Ip -Comando 'test -f /opt/sicna/.listo && docker compose version >/dev/null 2>&1 && echo listo' } catch { return $false }
    return ($s -match 'listo')
}

function Invoke-SicnaRemoto {
    <# Ejecuta /opt/sicna/app/bin/sicna.sh <acción> como root en la instancia. #>
    param([Parameter(Mandatory)][string]$Ip, [Parameter(Mandatory)][string]$Accion)
    Write-Info "-- sicna.sh $Accion"
    [void](Invoke-Ssh -Ip $Ip -Comando "sudo bash /opt/sicna/app/bin/sicna.sh $Accion")
}

# ------------------------------------------------------------------ HTTP (pruebas de humo)
function Invoke-Curl {
    <# curl.exe (incluido en Windows 10/11). Devuelve @{ Codigo; Cabeceras; Cuerpo }. #>
    param([string]$Url, [string]$Metodo = 'GET', [string]$Cuerpo = $null, [string[]]$Extra = @(), [int]$TimeoutSeg = 30)
    $a = @('-s', '-S', '--max-time', "$TimeoutSeg", '-X', $Metodo, '-D', '-', $Url) + $Extra
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = (Get-Command curl.exe).Source
    $psi.Arguments = ($a | ForEach-Object { ConvertTo-ArgumentoWindows $_ }) -join ' '
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardInput = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $p = [System.Diagnostics.Process]::Start($psi)
    if ($Cuerpo) { $p.StandardInput.Write($Cuerpo) }
    $p.StandardInput.Close()
    $tareaErr = $p.StandardError.ReadToEndAsync()
    $salida = $p.StandardOutput.ReadToEnd(); $p.WaitForExit()
    [void]$tareaErr.Result
    # Con redirecciones o "100 Continue" puede haber varios bloques de cabeceras: se usa el último.
    $bloques = [regex]::Split($salida, "`r?`n`r?`n")
    $cab = ''; $cuerpoResp = ''
    for ($i = 0; $i -lt $bloques.Count; $i++) {
        if ($bloques[$i] -match '^HTTP/') { $cab = $bloques[$i]; $cuerpoResp = ($bloques[($i + 1)..($bloques.Count - 1)] -join "`n`n") }
    }
    $codigo = 0
    if ($cab -match '^HTTP/\S+\s+(\d{3})') { $codigo = [int]$Matches[1] }
    return @{ Codigo = $codigo; Cabeceras = $cab; Cuerpo = $cuerpoResp }
}

function Get-Cabecera([string]$Cabeceras, [string]$Nombre) {
    foreach ($l in ($Cabeceras -split "`r?`n")) { if ($l -match "^${Nombre}:\s*(.+)$") { return $Matches[1].Trim() } }
    return $null
}

function Test-BalanceoApi {
    <# GET <base>/api x N: devuelve @{ No200; Vistas (hashtable X-Instance -> n); Secuencia } #>
    param([Parameter(Mandatory)][string]$Base, [int]$Veces = 12, [string[]]$Extra = @())
    $vistas = @{}; $no200 = 0; $sec = @()
    for ($i = 0; $i -lt $Veces; $i++) {
        $r = Invoke-Curl "$Base/api" 'GET' $null (@('-H', 'Cache-Control: no-cache') + $Extra)
        if ($r.Codigo -ne 200) { $no200++ }
        $inst = Get-Cabecera $r.Cabeceras 'X-Instance'
        if ($inst) { $vistas[$inst] = 1 + [int]$vistas[$inst]; $sec += $inst } else { $sec += '?' }
    }
    $alterna = ($vistas.ContainsKey('backend-1') -and $vistas.ContainsKey('backend-2'))
    return @{ No200 = $no200; Vistas = $vistas; Secuencia = ($sec -join ','); Alterna = $alterna }
}
