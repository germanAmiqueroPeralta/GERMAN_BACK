<#
.SYNOPSIS
  Simula en esta PC la instancia de Lightsail de SICNA y la prueba (sin tocar AWS).

.DESCRIPTION
  Usa el MISMO compose/docker-compose.lightsail.yml, Caddyfile.borde, Caddyfile.api-lb y herramientas que
  la instancia, más local/docker-compose.simulacion.yml:
    - cdn (Caddy) hace de la distribución de Lightsail: HTTPS en https://localhost:<PuertoHttps>.
    - postgres (con TLS) reemplaza a la base administrada sicna-pg.
    - sqlserver: SQL Server 2025 Express con BDHIS_PRUEBA restaurada de un respaldo NUEVO del SQL Server
      local (sqlcmd -E), login de solo lectura sicna_his_ro.
  Pasos: construir imágenes (y probar docker save + gzip + docker load como en el despliegue), levantar,
  migrar, seed --no-demo, restaurar HIS, pruebas de humo, memoria (docker stats) y, con -BajarAlTerminar,
  apagar y borrar volúmenes. Los secretos quedan en local\.secretos-sim\ (ignorada por git).

.EXAMPLE
  .\simular.ps1 -BajarAlTerminar
  .\simular.ps1 -Bajar
#>
[CmdletBinding()]
param(
    [string]$InstanciaSql = '.',
    [int]$PuertoHttps = 18443,
    [int]$PuertoHttp = 18088,
    [int]$PuertoBorde = 18080,
    [switch]$SinBuild,
    [switch]$SinPruebaCarga,
    [switch]$BajarAlTerminar,
    [switch]$Bajar
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\comunes.ps1')

$dirLocal = $PSScriptRoot
$proyecto = 'sicna-lightsail-sim'
$composeBase = Join-Path $script:DirCompose 'docker-compose.lightsail.yml'
$composeSim = Join-Path $dirLocal 'docker-compose.simulacion.yml'
$dirSec = Join-Path $dirLocal '.secretos-sim'
$envCompose = Join-Path $dirSec 'compose.env'
$base = "https://localhost:$PuertoHttps"
$imagenBack = 'sicna-back:lightsail-sim'
$imagenFront = 'sicna-front:lightsail-sim'
$baseHis = 'BDHIS_PRUEBA'

function Get-ArgsCompose { return @('compose', '-p', $proyecto, '-f', $composeBase, '-f', $composeSim, '--env-file', $envCompose) }
function Invoke-Sim {
    param([Parameter(Mandatory)][string[]]$Argumentos)
    $ErrorActionPreference = 'Continue'
    $a = (Get-ArgsCompose) + $Argumentos
    & docker @a
    if ($LASTEXITCODE -ne 0) { throw "Falló 'docker compose $($Argumentos -join ' ')' (código $LASTEXITCODE)" }
}
function Get-SalidaSim {
    param([Parameter(Mandatory)][string[]]$Argumentos, [switch]$PermitirFallo)
    $r = Invoke-Externo -Programa 'docker' -Argumentos ((Get-ArgsCompose) + $Argumentos)
    if ($r.Codigo -ne 0 -and -not $PermitirFallo) { throw "Falló 'docker compose $($Argumentos[0..2] -join ' ')': $($r.Error.Trim()) $($r.Salida.Trim())" }
    return $r.Salida
}
function Invoke-Curl-Sim([string]$Url, [string]$Metodo = 'GET', [string]$Cuerpo = $null, [string[]]$Extra = @()) {
    # -k: CA interna de Caddy (como el certificado de *.cloudfront.net, pero local).
    return Invoke-Curl $Url $Metodo $Cuerpo (@('-k') + $Extra)
}

# Variables que el compose interpola (además de compose.env).
$env:SICNA_ENV_DIR = $dirSec.Replace('\', '/')
$env:SICNA_DIR_RANGOS = (Join-Path $dirSec 'rangos').Replace('\', '/')
$env:SICNA_PUERTO_BORDE = "127.0.0.1:$PuertoBorde"
$env:SIM_PUERTO_HTTPS = "$PuertoHttps"
$env:SIM_PUERTO_HTTP = "$PuertoHttp"
$dirCarga = Join-Path ([System.IO.Path]::GetTempPath()) 'sicna-lightsail-sim-carga'
$env:SICNA_DIR_CARGA = $dirCarga.Replace('\', '/')

if ($Bajar) {
    Write-Paso 'Apagando la simulación y borrando sus volúmenes'
    if (Test-Path -LiteralPath $envCompose) { Invoke-Sim @('down', '-v', '--remove-orphans') }
    Remove-Item -LiteralPath $dirCarga -Recurse -Force -ErrorAction SilentlyContinue
    Write-Ok 'Simulación eliminada (los secretos de local\.secretos-sim se conservan)'
    return
}

# ------------------------------------------------------------------ 1. Requisitos
Write-Paso '1/8 Requisitos'
foreach ($c in @('docker', 'sqlcmd', 'curl.exe')) { if (-not (Test-Comando $c)) { throw "Falta $c" } }
$r = Invoke-Externo -Programa 'docker' -Argumentos @('info', '--format', '{{.OSType}}/{{.Architecture}} {{.MemTotal}}')
if ($r.Codigo -ne 0) { throw 'Docker no responde: abre Docker Desktop' }
Write-Ok "Docker $($r.Salida.Trim())"
$ocupados = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @($PuertoHttps, $PuertoHttp, $PuertoBorde) } | Select-Object -ExpandProperty LocalPort -Unique)
$propios = (Invoke-Externo -Programa 'docker' -Argumentos @('ps', '-q', '--filter', "label=com.docker.compose.project=$proyecto")).Salida.Trim()
if ($ocupados.Count -gt 0 -and -not $propios) { throw "Puertos ocupados: $($ocupados -join ', '). Usa -PuertoHttps / -PuertoHttp / -PuertoBorde." }
$redes = (Invoke-Externo -Programa 'docker' -Argumentos @('network', 'ls', '-q')).Salida -split "`r?`n" | Where-Object { $_ }
foreach ($red in $redes) {
    $info = (Invoke-Externo -Programa 'docker' -Argumentos @('network', 'inspect', $red, '--format', '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}')).Salida.Trim()
    if ($info -match '172\.28\.0\.0/24' -and $info -notmatch "^${proyecto}_") { throw "La subred 172.28.0.0/24 ya la usa la red de Docker '$info'." }
}
Write-Ok "Puertos $PuertoHttps (cdn HTTPS), $PuertoHttp (cdn HTTP) y $PuertoBorde (borde directo) libres; subred 172.28.0.0/24 libre"

# ------------------------------------------------------------------ 2. Secretos y archivos de entorno (como /opt/sicna/env)
Write-Paso '2/8 Secretos de la simulación (local\.secretos-sim, no se muestran)'
if (-not (Test-Path -LiteralPath $dirSec)) { New-Item -ItemType Directory -Path $dirSec | Out-Null; Set-AclSoloUsuario $dirSec 'F' -Carpeta }
$archivoSec = Join-Path $dirSec 'secretos.env'
$s = Read-ArchivoEnv $archivoSec
if (-not $s.ContainsKey('AUDIT_CHAIN_KEY')) {
    $s = @{ JWT_SECRET = (New-TextoAleatorio 48); AUDIT_CHAIN_KEY = (New-TextoAleatorio 48); MFA_ENCRYPTION_KEY = (New-ClaveMfa)
        DB_ADMIN_PASSWORD = (New-ClaveAlfanumerica 32); DB_PASSWORD = (New-ClaveAlfanumerica 32); MSSQL_SA_PASSWORD = (New-ClaveAlfanumerica 32); MSSQL_PASSWORD = (New-ClaveAlfanumerica 32) }
    Write-ArchivoLf $archivoSec @($s.Keys | Sort-Object | ForEach-Object { "$_=$($s[$_])" })
    Write-Ok 'Secretos generados'
} else { Write-Ok 'Se reutilizan los secretos existentes' }
Write-ArchivoLf (Join-Path $dirSec 'back.env') @("JWT_SECRET=$($s.JWT_SECRET)", "AUDIT_CHAIN_KEY=$($s.AUDIT_CHAIN_KEY)", "MFA_ENCRYPTION_KEY=$($s.MFA_ENCRYPTION_KEY)",
    'DB_HOST=postgres', "DB_PASSWORD=$($s.DB_PASSWORD)", "MSSQL_PASSWORD=$($s.MSSQL_PASSWORD)")
Write-ArchivoLf (Join-Path $dirSec 'mssql.env') @("MSSQL_SA_PASSWORD=$($s.MSSQL_SA_PASSWORD)")
Write-ArchivoLf (Join-Path $dirSec 'admin.env') @('DB_ADMIN_USER=sicna_owner', "DB_ADMIN_PASSWORD=$($s.DB_ADMIN_PASSWORD)")
Write-ArchivoLf (Join-Path $dirSec 'postgres.env') @("POSTGRES_PASSWORD=$($s.DB_ADMIN_PASSWORD)")
Write-ArchivoLf $envCompose @("IMAGEN_BACKEND=$imagenBack", "IMAGEN_FRONTEND=$imagenFront", "SICNA_HOST_PUBLICO=localhost:$PuertoHttps")
# En la simulación el único "CloudFront" de confianza es el contenedor cdn (IP fija 172.28.0.20).
Write-ArchivosRangos -Directorio (Join-Path $dirSec 'rangos') -Rangos @('172.28.0.20/32') -Fuente 'simulación local (cdn)'
Write-Ok 'back.env, mssql.env, admin.env, compose.env y rangos/*.caddy escritos'

# ------------------------------------------------------------------ 3. Imágenes (+ prueba del empaquetado del despliegue)
Write-Paso '3/8 Imágenes linux/amd64'
if (-not $SinBuild) {
    Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenBack, $script:DirBack)
    Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenFront, $script:DirFront)
    Write-Ok 'Imágenes construidas'
}
if (-not $SinPruebaCarga) {
    # Igual que desplegar.ps1: docker save -> gzip (.NET) -> docker load (en la instancia: gunzip | docker load).
    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ('sicna-sim-img-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Path $tmpDir | Out-Null
    try {
        $tar = Join-Path $tmpDir 'imagen-backend.tar'
        Invoke-Docker @('save', '-o', $tar, $imagenBack)
        $gz = "$tar.gz"
        $entrada = [System.IO.File]::OpenRead($tar)
        try { $salida = [System.IO.File]::Create($gz); try { $z = New-Object System.IO.Compression.GZipStream($salida, [System.IO.Compression.CompressionLevel]::Optimal); try { $entrada.CopyTo($z) } finally { $z.Dispose() } } finally { $salida.Dispose() } } finally { $entrada.Dispose() }
        $mbTar = (Get-Item -LiteralPath $tar).Length / 1MB; $mbGz = (Get-Item -LiteralPath $gz).Length / 1MB
        Remove-Item -LiteralPath $tar -Force
        $r = Invoke-Externo -Programa 'docker' -Argumentos @('load', '-q', '-i', $gz)
        if ($r.Codigo -ne 0) { throw "docker load del .tar.gz falló: $($r.Error)" }
        Write-Ok ("Empaquetado probado: {0} {1:N0} MB -> {2:N0} MB gzip; docker load: {3}" -f $imagenBack, $mbTar, $mbGz, $r.Salida.Trim())
    } finally { Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue }
}

# ------------------------------------------------------------------ 4. Respaldo nuevo de BDHIS_PRUEBA
Write-Paso "4/8 Respaldo nuevo de $baseHis ($InstanciaSql, autenticación de Windows)"
Remove-Item -LiteralPath $dirCarga -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $dirCarga | Out-Null
$servicio = if ($InstanciaSql -match '\\(.+)$') { 'MSSQL$' + $Matches[1] } else { 'MSSQLSERVER' }
$cuentaServicio = (Get-CimInstance Win32_Service -Filter "Name='$servicio'").StartName
$r = Invoke-Externo -Programa 'icacls' -Argumentos @($dirCarga, '/grant', "${cuentaServicio}:(OI)(CI)M")
if ($r.Codigo -ne 0) { throw "icacls falló: $($r.Salida)" }
$bak = Join-Path $dirCarga "$baseHis.bak"
$r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSql, '-E', '-C', '-b', '-Q', "BACKUP DATABASE [$baseHis] TO DISK = N'$bak' WITH COPY_ONLY, INIT, FORMAT, COMPRESSION, CHECKSUM, STATS = 50")
if ($r.Codigo -ne 0) { throw "BACKUP falló: $($r.Salida) $($r.Error)" }
Write-Ok ("Respaldo COPY_ONLY de {0:N1} MB en {1}" -f ((Get-Item -LiteralPath $bak).Length / 1MB), $dirCarga)

# Herramientas como en /opt/sicna/app/tools: las de AWS se reutilizan tal cual + mssql_restaurar.py.
$dirTools = Join-Path $dirCarga 'tools'
New-Item -ItemType Directory -Path $dirTools | Out-Null
foreach ($f in @('pg_bootstrap.py', 'mssql_admin.py')) { Copy-Item -LiteralPath (Join-Path $script:DirToolsAws $f) -Destination $dirTools }
Copy-Item -LiteralPath (Join-Path $script:DirCompose 'tools\mssql_restaurar.py') -Destination $dirTools
$volTools = "$($dirTools.Replace('\', '/')):/tools:ro"

# ------------------------------------------------------------------ 5. SQL Server + PostgreSQL, HIS y migraciones
Write-Paso '5/8 sqlserver y postgres; restaurar HIS (WITH MOVE), login de solo lectura, migraciones'
Invoke-Sim @('up', '-d', '--wait', 'sqlserver', 'postgres')
Write-Ok 'sqlserver (SQL Server 2025 Express) y postgres sanos'
$env:MSSQL_HOST = 'sqlserver'; $env:MSSQL_ADMIN_USER = 'sa'; $env:MSSQL_ADMIN_PASSWORD = $s.MSSQL_SA_PASSWORD; $env:MSSQL_APP_PASSWORD = $s.MSSQL_PASSWORD
$env:DB_ADMIN_USER = 'sicna_owner'; $env:DB_ADMIN_PASSWORD = $s.DB_ADMIN_PASSWORD
try {
    $run = @('run', '--rm', '--no-deps', '-T', '-v', $volTools)
    Invoke-Sim ($run + @('-e', 'MSSQL_HOST', '-e', 'MSSQL_ADMIN_USER', '-e', 'MSSQL_ADMIN_PASSWORD', 'backend-1', 'python', '/tools/mssql_restaurar.py', 'restaurar', '--db', $baseHis, '--bak', "/carga/$baseHis.bak"))
    Invoke-Sim ($run + @('-e', 'MSSQL_HOST', '-e', 'MSSQL_ADMIN_USER', '-e', 'MSSQL_ADMIN_PASSWORD', '-e', 'MSSQL_APP_PASSWORD', 'backend-1', 'python', '/tools/mssql_admin.py', 'login-lectura', '--db', $baseHis, '--login', 'sicna_his_ro'))
    $verif = Get-SalidaSim ($run + @('-e', 'MSSQL_HOST', '-e', 'MSSQL_APP_PASSWORD', 'backend-1', 'python', '/tools/mssql_restaurar.py', 'verificar-lectura', '--db', $baseHis, '--login', 'sicna_his_ro')) -PermitirFallo
    $verif.Trim() -split "`n" | ForEach-Object { Write-Info $_ }
    Invoke-Sim ($run + @('-e', 'DB_ADMIN_USER', '-e', 'DB_ADMIN_PASSWORD', 'backend-1', 'python', '/tools/pg_bootstrap.py'))
    Invoke-Sim ($run + @('-e', 'DB_ADMIN_USER', '-e', 'DB_ADMIN_PASSWORD', 'backend-1', 'python', 'scripts/migrate.py'))
} finally {
    foreach ($v in @('MSSQL_HOST', 'MSSQL_ADMIN_USER', 'MSSQL_ADMIN_PASSWORD', 'MSSQL_APP_PASSWORD', 'DB_ADMIN_USER', 'DB_ADMIN_PASSWORD')) { Remove-Item "Env:\$v" -ErrorAction SilentlyContinue }
}
Remove-Item -LiteralPath $bak -Force
Write-Ok 'HIS restaurada, login sicna_his_ro creado, rol sicna_app y migraciones aplicadas; .bak temporal borrado'

# ------------------------------------------------------------------ 6. Arranque y seed
Write-Paso '6/8 Arrancando borde, frontend, backend-1, backend-2, api-lb y cdn; seed --no-demo'
Invoke-Sim @('up', '-d', '--wait')
Write-Ok 'Contenedores sanos'
$salidaSeed = Get-SalidaSim @('exec', '-T', 'backend-1', 'python', '-m', 'scripts.seed', '--no-demo')
$salidaSeed.Trim() -split "`n" | Select-Object -Last 3 | ForEach-Object { Write-Info $_ }
$archivoUsuarios = Join-Path $dirSec 'usuarios.txt'
if ($salidaSeed -match 'guardadas en (/\S+)') {
    $ruta = $Matches[1]
    $contenido = Get-SalidaSim @('exec', '-T', 'backend-1', 'cat', $ruta)
    Write-ArchivoLf $archivoUsuarios @($contenido -split "`r?`n" | Where-Object { $_ -and $_ -notmatch '^#' })
    [void](Get-SalidaSim @('exec', '-T', 'backend-1', 'rm', '-f', $ruta))
    $contenido = $null
    Write-Ok 'Contraseñas iniciales en local\.secretos-sim\usuarios.txt; archivo temporal del contenedor borrado'
} else { Write-Ok 'Los usuarios ya existían' }

# ------------------------------------------------------------------ 7. Pruebas de humo
Write-Paso "7/8 Pruebas de humo ($base, como la URL de la distribución)"
$resultados = New-Object System.Collections.ArrayList
function Add-Resultado([string]$Prueba, [bool]$Ok, [string]$Detalle) {
    [void]$resultados.Add([pscustomobject]@{ Prueba = $Prueba; Resultado = $(if ($Ok) { 'OK' } else { 'FALLA' }); Detalle = $Detalle })
}
$listo = $false
for ($i = 0; $i -lt 30 -and -not $listo; $i++) { $r = Invoke-Curl-Sim "$base/api"; if ($r.Codigo -eq 200) { $listo = $true } else { Start-Sleep -Seconds 2 } }

$r = Invoke-Curl-Sim "$base/login"
Add-Resultado 'GET /login por HTTPS (cdn -> borde -> frontend)' ($r.Codigo -eq 200) "HTTP $($r.Codigo); HSTS: $([bool](Get-Cabecera $r.Cabeceras 'Strict-Transport-Security'))"

$b = Test-BalanceoApi -Base $base -Veces 12 -Extra @('-k')
$txt = ($b.Vistas.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', '
Add-Resultado 'GET /api x12 (X-Instance alterna)' ($b.No200 -eq 0 -and $b.Alterna) "no-200: $($b.No200); $txt; $($b.Secuencia)"

$r = Invoke-Curl-Sim "http://localhost:$PuertoHttp/login"
$loc = Get-Cabecera $r.Cabeceras 'Location'
Add-Resultado 'Visitante por HTTP -> 308 a HTTPS (borde)' ($r.Codigo -eq 308 -and $loc -eq "https://localhost:$PuertoHttps/login") "HTTP $($r.Codigo) $loc"

$r = Invoke-Curl-Sim "http://127.0.0.1:$PuertoBorde/api" 'GET' $null @('-H', 'X-Forwarded-For: 198.51.100.10')
Add-Resultado 'Acceso directo al borde (sin CloudFront) -> 403 (FR-021)' ($r.Codigo -eq 403) "HTTP $($r.Codigo)"

# Frontend -> api-lb -> backends (server actions) también balancea.
$js = "(async()=>{const s=[];for(let i=0;i<8;i++){const r=await fetch('http://api-lb:8080/api');s.push(r.headers.get('x-instance'))}console.log(s.join(','))})()"
$sj = (Get-SalidaSim @('exec', '-T', 'frontend', 'node', '-e', $js)).Trim()
Add-Resultado 'frontend -> api-lb x8 (balanceo interno)' (@($sj.Split(',') | Select-Object -Unique).Count -ge 2) $sj

# IP real: el visitante (simulado 203.0.113.50) manda un X-Forwarded-For falso (198.51.100.9) por el cdn.
$cuerpoLogin = '{"username":"sim_ip_cdn","password":"x"}'
[void](Invoke-Curl-Sim "$base/api/auth/login" 'POST' $cuerpoLogin @('-H', 'Content-Type: application/json', '-H', 'X-Forwarded-For: 198.51.100.9', '-H', 'X-Sim-Ip-Visitante: 203.0.113.50', '--data-binary', '@-'))
Start-Sleep -Seconds 1
$q = "SELECT coalesce(string_agg(DISTINCT details->>'username' || '@' || host(ip_address), ', '), '-') FROM audit_log WHERE action = 'LOGIN_FAILED' AND details->>'username' LIKE 'sim_ip%'"
$ips = (Get-SalidaSim @('exec', '-T', 'postgres', 'psql', '-U', 'sicna_owner', '-d', 'sicna', '-tAc', $q)).Trim()
Add-Resultado 'IP del cliente en auditoría (XFF falso ignorado)' (($ips -match 'sim_ip_cdn@203\.0\.113\.50') -and ($ips -notmatch '198\.51\.100\.9')) $ips

# HIS: lectura por el único punto de acceso de la app y escritura rechazada.
$py = "import asyncio;from src.core.db.sqlserver import sqlserver_fetch as f;r=asyncio.run(f('SELECT TOP 3 name FROM sys.tables ORDER BY name'));print(len(r))"
try { $h = (Get-SalidaSim @('exec', '-T', 'backend-1', 'python', '-c', $py)).Trim(); Add-Resultado 'HIS: sqlserver_fetch como sicna_his_ro' ($h -match '^\d+$' -and [int]$h -gt 0) "$h filas" }
catch { Add-Resultado 'HIS: sqlserver_fetch como sicna_his_ro' $false $_.Exception.Message }
Add-Resultado 'HIS: escritura rechazada (CREATE/DELETE/UPDATE)' ($verif -match 'OK: el login lee y SQL Server rechaza toda escritura') (($verif -split "`n" | Where-Object { $_ -match 'rechazado' }) -join '; ').Trim()

# Sesión de admin con MFA (como en deploy/aws/local/simular.ps1) y endpoints de HIS.
function Get-CodigoTotp([string]$Secreto, [long]$Paso) {
    $alfabeto = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; $bits = ''
    foreach ($c in $Secreto.ToUpper().TrimEnd('=').ToCharArray()) { $bits += [Convert]::ToString($alfabeto.IndexOf($c), 2).PadLeft(5, '0') }
    $clave = New-Object byte[] ([Math]::Floor($bits.Length / 8))
    for ($i = 0; $i -lt $clave.Length; $i++) { $clave[$i] = [Convert]::ToByte($bits.Substring($i * 8, 8), 2) }
    $contador = [BitConverter]::GetBytes([long]$Paso); if ([BitConverter]::IsLittleEndian) { [Array]::Reverse($contador) }
    $hmac = New-Object System.Security.Cryptography.HMACSHA1 (, $clave); $h = $hmac.ComputeHash($contador)
    $o = $h[$h.Length - 1] -band 0x0F
    $v = (([int]$h[$o] -band 0x7F) -shl 24) -bor ([int]$h[$o + 1] -shl 16) -bor ([int]$h[$o + 2] -shl 8) -bor [int]$h[$o + 3]
    return ($v % 1000000).ToString('000000')
}
function Get-PasoTotp { return [long][Math]::Floor(([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) / 30) }
$cred = @{}
if (Test-Path $archivoUsuarios) { foreach ($l in [System.IO.File]::ReadAllLines($archivoUsuarios)) { $p = $l.Split("`t"); if ($p.Count -eq 2) { $cred[$p[0]] = $p[1] } } }
$archivoTotp = Join-Path $dirSec 'admin-totp.txt'
if ($cred.ContainsKey('admin')) {
    $tarro = Join-Path $dirSec 'cookies-sim.txt'
    $json = @('-H', 'Content-Type: application/json', '--data-binary', '@-')
    try {
        $cuerpo = (@{ username = 'admin'; password = $cred['admin'] } | ConvertTo-Json -Compress)
        $r = Invoke-Curl-Sim "$base/api/auth/login" 'POST' $cuerpo ($json + @('-c', $tarro))
        $datos = $null; try { $datos = ($r.Cuerpo | ConvertFrom-Json).data } catch { }
        $pideMfa = ($null -ne $datos -and $datos.PSObject.Properties['mfa_required'] -and $datos.mfa_required)
        if ($r.Codigo -eq 200 -and -not $pideMfa) {
            $rs = Invoke-Curl-Sim "$base/api/auth/mfa/setup" 'POST' (@{ password = $cred['admin'] } | ConvertTo-Json -Compress) ($json + @('-b', $tarro))
            $secreto = ($rs.Cuerpo | ConvertFrom-Json).data.secret
            Write-ArchivoSinBom $archivoTotp $secreto
            $paso = Get-PasoTotp
            $re = Invoke-Curl-Sim "$base/api/auth/mfa/enable" 'POST' (@{ code = (Get-CodigoTotp $secreto $paso) } | ConvertTo-Json -Compress) ($json + @('-b', $tarro))
            Add-Resultado 'Activar MFA del admin' ($rs.Codigo -eq 200 -and $re.Codigo -eq 200) "setup HTTP $($rs.Codigo), enable HTTP $($re.Codigo)"
            $secreto = $null
            while ((Get-PasoTotp) -le $paso) { Start-Sleep -Seconds 2 }
            $r = Invoke-Curl-Sim "$base/api/auth/login" 'POST' $cuerpo ($json + @('-c', $tarro))
            try { $datos = ($r.Cuerpo | ConvertFrom-Json).data } catch { $datos = $null }
        }
        $cuerpo = $null
        $sesionOk = $false
        if ($null -ne $datos -and $datos.PSObject.Properties['mfa_token'] -and (Test-Path $archivoTotp)) {
            $codigo = Get-CodigoTotp ([System.IO.File]::ReadAllText($archivoTotp).Trim()) (Get-PasoTotp)
            $rm = Invoke-Curl-Sim "$base/api/auth/login/mfa" 'POST' (@{ mfa_token = $datos.mfa_token; code = $codigo } | ConvertTo-Json -Compress) ($json + @('-c', $tarro))
            $sesionOk = ($rm.Codigo -eq 200)
            Add-Resultado 'Login admin con MFA (contraseña + TOTP)' $sesionOk "login HTTP $($r.Codigo), login/mfa HTTP $($rm.Codigo)"
        } else { Add-Resultado 'Login admin con MFA (contraseña + TOTP)' $false "login HTTP $($r.Codigo) sin mfa_token" }
        if ($sesionOk) {
            foreach ($ep in @('/api/auth/me', '/api/his/facilities', '/api/his/summary', '/api/his/stats')) {
                $r2 = Invoke-Curl-Sim "$base$ep" 'GET' $null @('-b', $tarro)
                $msg = ''; if ($r2.Codigo -ne 200 -and $r2.Cuerpo -match '"msg"\s*:\s*"([^"]+)"') { $msg = " - $($Matches[1])" }
                Add-Resultado "GET $ep (sesión admin)" ($r2.Codigo -eq 200) "HTTP $($r2.Codigo) via $(Get-Cabecera $r2.Cabeceras 'X-Instance')$msg"
            }
        }
    } finally { Remove-ArchivoSeguro $tarro }
    $cred = $null
} else { Add-Resultado 'Login admin' $false 'sin credenciales del seed' }

# Memoria: ¿entra en una instancia de 4 GB?
$stats = (Invoke-Externo -Programa 'docker' -Argumentos @('stats', '--no-stream', '--format', '{{.Name}}|{{.MemUsage}}')).Salida -split "`r?`n" | Where-Object { $_ -match "^${proyecto}-" }
$totalMb = 0.0; $filasMem = @()
foreach ($l in $stats) {
    $p = $l.Split('|'); $uso = ($p[1] -split '/')[0].Trim()
    $mb = 0.0
    if ($uso -match '^([\d.]+)\s*GiB') { $mb = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture) * 1024 }
    elseif ($uso -match '^([\d.]+)\s*MiB') { $mb = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture) }
    elseif ($uso -match '^([\d.]+)\s*KiB') { $mb = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture) / 1024 }
    $nombre = $p[0] -replace "^${proyecto}-", '' -replace '-1$', ''
    $filasMem += [pscustomobject]@{ Contenedor = $nombre; Uso = $p[1].Trim(); MB = [Math]::Round($mb, 0) }
    if ($nombre -notin @('postgres', 'cdn')) { $totalMb += $mb }
}
$filasMem | Sort-Object MB -Descending | Format-Table -AutoSize | Out-String | Write-Host
# En la instancia no corren postgres (base administrada) ni cdn (es la distribución). Ubuntu usa ~350 MB.
$enInstancia = $totalMb + 350
Add-Resultado 'Memoria de la instancia (contenedores + ~350 MB de Ubuntu) < 4096 MB' ($enInstancia -lt 4096) ("{0:N0} MB de contenedores de la instancia; ~{1:N0} MB con el sistema (+2 GB de swap)" -f $totalMb, $enInstancia)

$resultados | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host
$fallas = @($resultados | Where-Object { $_.Resultado -ne 'OK' }).Count

# ------------------------------------------------------------------ 8. Fin
Write-Paso '8/8 Fin'
if ($BajarAlTerminar) {
    Invoke-Sim @('down', '-v', '--remove-orphans')
    Remove-Item -LiteralPath $dirCarga -Recurse -Force -ErrorAction SilentlyContinue
    Write-Ok 'Simulación apagada, volúmenes y carpeta temporal borrados'
} else {
    Write-Info "Abre $base (advertencia de certificado: CA interna de Caddy). Usuarios: local\.secretos-sim\usuarios.txt"
    Write-Info 'Apagar y borrar: .\simular.ps1 -Bajar'
}
if ($fallas -gt 0) { throw "$fallas prueba(s) fallaron" }
Write-Ok "Todas las pruebas pasaron ($($resultados.Count))"
