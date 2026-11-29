<#
.SYNOPSIS
  Simula en esta PC la arquitectura de AWS de SICNA y la prueba (sin tocar AWS).

.DESCRIPTION
  Construye las imágenes de srs-back y srs-front, levanta: borde (Caddy = CloudFront + ALB) en
  https://localhost:8443 y http://localhost:8088, frontend, backend-1, backend-2, api-lb (el mismo
  balanceador interno que en la EC2) y un PostgreSQL nuevo con TLS. El HIS es la BDHIS_PRUEBA del
  SQL Server local, leída con el login de solo lectura sicna_his_ro (lo crea este script con
  autenticación de Windows: requiere ser sysadmin del SQL Server local).
  Después crea el rol sicna_app, migra, corre el seed --no-demo y hace las pruebas de humo.
  Los secretos de la simulación quedan en local\.secretos\ (ignorada por git); nunca se imprimen.

.EXAMPLE
  .\simular.ps1                    # construye, levanta y prueba (queda encendido)
  .\simular.ps1 -BajarAlTerminar   # igual, y al final lo apaga y borra sus volúmenes
  .\simular.ps1 -Bajar             # solo apaga y borra la simulación
#>
[CmdletBinding()]
param(
    [string]$InstanciaSql = '.',
    [int]$PuertoHttps = 8443,
    [int]$PuertoHttp = 8088,
    [switch]$SinBuild,
    [switch]$BajarAlTerminar,
    [switch]$Bajar
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\comunes.ps1')

$dirLocal = $PSScriptRoot
$archivoCompose = Join-Path $dirLocal 'docker-compose.simulacion.yml'
$dirSecretos = Join-Path $dirLocal '.secretos'
$dirTools = Join-Path $script:DirAws 'compose\tools'
$env:SIM_PUERTO_HTTPS = "$PuertoHttps"
$env:SIM_PUERTO_HTTP = "$PuertoHttp"
$base = "https://localhost:$PuertoHttps"

function Invoke-Sim {
    param([Parameter(Mandatory)][string[]]$Argumentos)
    # PowerShell 5.1: con 'Stop', el stderr de un programa (p. ej. el progreso de docker) se vuelve error
    # si la salida esta redirigida. Se decide por el codigo de salida.
    $ErrorActionPreference = 'Continue'
    & docker compose -f $archivoCompose -p sicna-sim @Argumentos
    if ($LASTEXITCODE -ne 0) { throw "Falló 'docker compose $($Argumentos -join ' ')' (código $LASTEXITCODE)" }
}
function Get-SalidaSim {
    param([Parameter(Mandatory)][string[]]$Argumentos)
    $r = Invoke-Externo -Programa 'docker' -Argumentos (@('compose', '-f', $archivoCompose, '-p', 'sicna-sim') + $Argumentos)
    if ($r.Codigo -ne 0) { throw "Falló 'docker compose $($Argumentos[0..2] -join ' ')': $($r.Error.Trim())" }
    return $r.Salida
}
function Read-ArchivoEnv([string]$Ruta) {
    $h = @{}
    foreach ($l in [System.IO.File]::ReadAllLines($Ruta)) { if ($l -match '^([A-Z_]+)=(.*)$') { $h[$Matches[1]] = $Matches[2] } }
    return $h
}
function Invoke-Curl {
    <# curl.exe (incluido en Windows 10/11). Devuelve @{ Codigo; Cabeceras; Cuerpo }. -k: CA interna de Caddy. #>
    param([string]$Url, [string]$Metodo = 'GET', [string]$Cuerpo = $null, [string[]]$Extra = @())
    $a = @('-k', '-s', '-S', '--max-time', '30', '-X', $Metodo, '-D', '-', $Url) + $Extra
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = (Get-Command curl.exe).Source
    $psi.Arguments = ($a | ForEach-Object { ConvertTo-ArgumentoWindows $_ }) -join ' '
    $psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true; $psi.RedirectStandardInput = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    if ($Cuerpo) { $p.StandardInput.Write($Cuerpo) }
    $p.StandardInput.Close()
    $salida = $p.StandardOutput.ReadToEnd(); $p.WaitForExit()
    $partes = $salida -split "`r?`n`r?`n", 2
    $cab = $partes[0]
    $codigo = 0
    if ($cab -match '^HTTP/\S+\s+(\d{3})') { $codigo = [int]$Matches[1] }
    return @{ Codigo = $codigo; Cabeceras = $cab; Cuerpo = $(if ($partes.Count -gt 1) { $partes[1] } else { '' }) }
}
function Get-Cabecera([string]$Cabeceras, [string]$Nombre) {
    foreach ($l in ($Cabeceras -split "`r?`n")) { if ($l -match "^${Nombre}:\s*(.+)$") { return $Matches[1].Trim() } }
    return $null
}

if ($Bajar) {
    Write-Paso 'Apagando la simulación y borrando sus volúmenes'
    Invoke-Sim @('down', '-v', '--remove-orphans')
    Write-Ok 'Simulación eliminada (los secretos de local\.secretos se conservan)'
    return
}

# ------------------------------------------------------------------ 1. Requisitos
Write-Paso '1/7 Requisitos'
if (-not (Test-Comando 'docker')) { throw 'Falta Docker Desktop' }
$r = Invoke-Externo -Programa 'docker' -Argumentos @('info', '--format', '{{.OSType}}/{{.Architecture}}')
if ($r.Codigo -ne 0) { throw 'Docker no responde: abre Docker Desktop' }
Write-Ok "Docker $($r.Salida.Trim())"
if (-not (Test-Comando 'sqlcmd')) { throw 'Falta sqlcmd (para crear el login de solo lectura en el SQL Server local)' }
if (-not (Test-Comando 'curl.exe')) { throw 'Falta curl.exe' }
$ocupados = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @($PuertoHttps, $PuertoHttp) } |
        Select-Object -ExpandProperty LocalPort -Unique)
$propios = Get-SalidaSim @('ps', '-q', 'borde')
if ($ocupados.Count -gt 0 -and -not $propios.Trim()) { throw "Puertos ocupados: $($ocupados -join ', '). Usa -PuertoHttps / -PuertoHttp." }
Write-Ok "Puertos $PuertoHttps (HTTPS) y $PuertoHttp (HTTP) libres"

# ------------------------------------------------------------------ 2. Secretos locales
Write-Paso '2/7 Secretos de la simulación (local\.secretos, no se muestran)'
if (-not (Test-Path $dirSecretos)) {
    New-Item -ItemType Directory -Path $dirSecretos | Out-Null
    $r = Invoke-Externo -Programa 'icacls' -Argumentos @($dirSecretos, '/inheritance:r', '/grant:r', "$($env:USERNAME):(OI)(CI)F")
    if ($r.Codigo -ne 0) { throw "icacls falló sobre $dirSecretos" }
}
$envBack = Join-Path $dirSecretos 'back.env'
$envPg = Join-Path $dirSecretos 'postgres.env'
if (-not (Test-Path $envBack)) {
    Write-ArchivoSinBom $envBack (@(
            "JWT_SECRET=$(New-TextoAleatorio 48)",
            "AUDIT_CHAIN_KEY=$(New-TextoAleatorio 48)",
            "MFA_ENCRYPTION_KEY=$(New-ClaveMfa)",
            "DB_PASSWORD=$(New-ClaveAlfanumerica 32)",
            "MSSQL_PASSWORD=$(New-ClaveAlfanumerica 32)"
        ) -join "`n")
    Write-ArchivoSinBom $envPg "POSTGRES_PASSWORD=$(New-ClaveAlfanumerica 32)`n"
    Write-Ok 'Secretos generados'
} else { Write-Ok 'Se reutilizan los secretos existentes' }
$sec = Read-ArchivoEnv $envBack
$secPg = Read-ArchivoEnv $envPg

# ------------------------------------------------------------------ 3. Login de solo lectura en el SQL Server local
Write-Paso "3/7 Login de solo lectura sicna_his_ro en BDHIS_PRUEBA ($InstanciaSql)"
$env:SICNA_HIS_RO_PASSWORD = $sec['MSSQL_PASSWORD']
try {
    $r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSql, '-E', '-C', '-b', '-i', (Join-Path $dirLocal 'his_login_lectura.sql'))
} finally { Remove-Item Env:\SICNA_HIS_RO_PASSWORD -ErrorAction SilentlyContinue }
if ($r.Codigo -ne 0) { throw "No se pudo crear el login (¿eres sysadmin del SQL Server local?): $($r.Salida) $($r.Error)" }
Write-Ok ($r.Salida.Trim() -split "`n" | Select-Object -Last 1)

# ------------------------------------------------------------------ 4. Imágenes y base de datos
Write-Paso '4/7 Imágenes y PostgreSQL'
if (-not $SinBuild) { Invoke-Sim @('build') ; Write-Ok 'Imágenes sicna-back:sim y sicna-front:sim construidas' }
Invoke-Sim @('up', '-d', '--wait', 'postgres')
$env:DB_ADMIN_USER = 'sicna_owner'
$env:DB_ADMIN_PASSWORD = $secPg['POSTGRES_PASSWORD']
try {
    Invoke-Sim @('run', '--rm', '--no-deps', '-T', '-e', 'DB_ADMIN_USER', '-e', 'DB_ADMIN_PASSWORD', '-v', "${dirTools}:/tools:ro", 'backend-1', 'python', '/tools/pg_bootstrap.py')
    Invoke-Sim @('run', '--rm', '--no-deps', '-T', '-e', 'DB_ADMIN_USER', '-e', 'DB_ADMIN_PASSWORD', 'backend-1', 'python', 'scripts/migrate.py')
} finally {
    Remove-Item Env:\DB_ADMIN_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:\DB_ADMIN_USER -ErrorAction SilentlyContinue
}
Write-Ok 'Rol sicna_app creado y migraciones aplicadas como sicna_owner'

# ------------------------------------------------------------------ 5. Arranque y seed
Write-Paso '5/7 Arrancando frontend, backend-1, backend-2, api-lb y borde'
Invoke-Sim @('up', '-d', '--wait')
Write-Ok 'Contenedores sanos'
$salidaSeed = Get-SalidaSim @('exec', '-T', 'backend-1', 'python', '-m', 'scripts.seed', '--no-demo')
$salidaSeed.Trim() -split "`n" | Select-Object -Last 4 | ForEach-Object { Write-Info $_ }
$archivoUsuarios = Join-Path $dirSecretos 'usuarios.txt'
if ($salidaSeed -match 'guardadas en (/\S+)') {
    $ruta = $Matches[1]
    $contenido = Get-SalidaSim @('exec', '-T', 'backend-1', 'cat', $ruta)
    Write-ArchivoSinBom $archivoUsuarios (($contenido -split "`n" | Where-Object { $_ -and $_ -notmatch '^#' }) -join "`n")
    [void](Get-SalidaSim @('exec', '-T', 'backend-1', 'rm', '-f', $ruta))
    $contenido = $null
    Write-Ok "Contraseñas iniciales guardadas en local\.secretos\usuarios.txt; archivo temporal del contenedor borrado"
} else { Write-Ok 'Los usuarios ya existían (contraseñas en local\.secretos\usuarios.txt de una corrida anterior)' }

# ------------------------------------------------------------------ 6. Pruebas de humo
Write-Paso "6/7 Pruebas de humo ($base)"
$resultados = New-Object System.Collections.ArrayList
function Add-Resultado([string]$Prueba, [bool]$Ok, [string]$Detalle) {
    [void]$resultados.Add([pscustomobject]@{ Prueba = $Prueba; Resultado = $(if ($Ok) { 'OK' } else { 'FALLA' }); Detalle = $Detalle })
}

# Caddy marca sanas las réplicas tras su primer health check (~10 s): se espera antes de medir.
$listo = $false
for ($i = 0; $i -lt 30 -and -not $listo; $i++) {
    $r = Invoke-Curl "$base/api"
    if ($r.Codigo -eq 200) { $listo = $true } else { Start-Sleep -Seconds 2 }
}
if (-not $listo) { Write-Aviso 'El borde aún no responde 200 en /api tras 60 s' }

$r = Invoke-Curl "$base/login"
Add-Resultado 'GET /login por HTTPS (borde)' ($r.Codigo -eq 200) "HTTP $($r.Codigo); HSTS: $([bool](Get-Cabecera $r.Cabeceras 'Strict-Transport-Security'))"

$vistas = @{}; $no200 = 0
for ($i = 0; $i -lt 12; $i++) {
    $r = Invoke-Curl "$base/api"
    if ($r.Codigo -ne 200) { $no200++ }
    $inst = Get-Cabecera $r.Cabeceras 'X-Instance'
    if ($inst) { $vistas[$inst] = 1 + [int]$vistas[$inst] }
}
$txt = ($vistas.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', '
Add-Resultado 'GET /api x12 por el borde (como el ALB)' ($no200 -eq 0 -and $vistas.Count -ge 2) "no-200: $no200; X-Instance: $txt"

$r = Invoke-Curl "http://localhost:$PuertoHttp/api"
Add-Resultado 'GET /api por HTTP plano (listener ALB)' ($r.Codigo -eq 200) "HTTP $($r.Codigo)"

# Balanceo interno frontend -> api-lb -> backends, y confianza en X-Forwarded-For solo desde api-lb.
$js = "(async()=>{const s=[];for(let i=0;i<8;i++){const r=await fetch('http://api-lb:8080/api');s.push(r.headers.get('x-instance'))}" +
"const l=await fetch('http://api-lb:8080/api/auth/login',{method:'POST',headers:{'content-type':'application/json','x-forwarded-for':'203.0.113.77','user-agent':'sicna-sim'},body:JSON.stringify({username:'sim_no_existe',password:'x'})});" +
"console.log(s.join(',')+'|'+l.status)})()"
$salidaJs = (Get-SalidaSim @('exec', '-T', 'frontend', 'node', '-e', $js)).Trim()
$partesJs = $salidaJs.Split('|')
$internas = $partesJs[0].Split(',') | Group-Object | ForEach-Object { "$($_.Name)=$($_.Count)" }
Add-Resultado 'frontend -> api-lb x8 (balanceo interno)' (@($partesJs[0].Split(',') | Select-Object -Unique).Count -ge 2) ($internas -join ', ')

# Login fallido directo al borde con X-Forwarded-For falsificado: NO debe creerse (el borde no es proxy de confianza).
[void](Invoke-Curl "$base/api/auth/login" 'POST' '{"username":"sim_no_existe_2","password":"x"}' @('-H', 'Content-Type: application/json', '-H', 'X-Forwarded-For: 198.51.100.9', '--data-binary', '@-'))
Start-Sleep -Seconds 1
$q = "SELECT coalesce(string_agg(DISTINCT details->>'username' || '@' || host(ip_address), ', '), '-') FROM audit_log WHERE action = 'LOGIN_FAILED' AND details->>'username' LIKE 'sim_no_existe%'"
$ips = (Get-SalidaSim @('exec', '-T', 'postgres', 'psql', '-U', 'sicna_owner', '-d', 'sicna', '-tAc', $q)).Trim()
$okXff = ($ips -match 'sim_no_existe@203\.0\.113\.77') -and ($ips -notmatch '198\.51\.100\.9')
Add-Resultado 'IP del cliente en auditoría (XFF solo desde api-lb)' $okXff $ips

# HIS: conexión cifrada con el login de solo lectura desde el contenedor y guarda de solo lectura.
$py = "import asyncio;from src.core.db.sqlserver import sqlserver_fetch as f;r=asyncio.run(f('SELECT TOP 3 name FROM sys.tables ORDER BY name'));print(len(r))"
$hisOk = $false; $hisDet = ''
try { $hisDet = (Get-SalidaSim @('exec', '-T', 'backend-1', 'python', '-c', $py)).Trim(); $hisOk = ($hisDet -match '^\d+$' -and [int]$hisDet -gt 0); $hisDet = "$hisDet tablas leídas como sicna_his_ro" }
catch { $hisDet = $_.Exception.Message }
Add-Resultado 'HIS (BDHIS_PRUEBA) desde backend-1' $hisOk $hisDet

function Get-CodigoTotp([string]$Secreto, [long]$Paso) {
    <# TOTP RFC 6238 (SHA1, 6 dígitos, 30 s), igual que src/core/security/totp.py. #>
    $alfabeto = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
    $bits = ''
    foreach ($c in $Secreto.ToUpper().TrimEnd('=').ToCharArray()) { $bits += [Convert]::ToString($alfabeto.IndexOf($c), 2).PadLeft(5, '0') }
    $clave = New-Object byte[] ([Math]::Floor($bits.Length / 8))
    for ($i = 0; $i -lt $clave.Length; $i++) { $clave[$i] = [Convert]::ToByte($bits.Substring($i * 8, 8), 2) }
    $contador = [BitConverter]::GetBytes([long]$Paso)
    if ([BitConverter]::IsLittleEndian) { [Array]::Reverse($contador) }
    $hmac = New-Object System.Security.Cryptography.HMACSHA1 (, $clave)
    $h = $hmac.ComputeHash($contador)
    $o = $h[$h.Length - 1] -band 0x0F
    $v = (([int]$h[$o] -band 0x7F) -shl 24) -bor ([int]$h[$o + 1] -shl 16) -bor ([int]$h[$o + 2] -shl 8) -bor [int]$h[$o + 3]
    return ($v % 1000000).ToString('000000')
}
function Get-PasoTotp { return [long][Math]::Floor(([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) / 30) }
function Wait-PasoNuevo([long]$Usado) { while ((Get-PasoTotp) -le $Usado) { Start-Sleep -Seconds 2 } }

# Sesión de admin (contraseña aleatoria del seed, se lee del archivo y no se imprime). En producción el
# admin necesita MFA para usar la API: la simulación lo activa (secreto TOTP en local\.secretos) y luego
# entra con usuario + contraseña + código, como lo haría la app autenticadora.
$cred = @{}
if (Test-Path $archivoUsuarios) {
    foreach ($l in [System.IO.File]::ReadAllLines($archivoUsuarios)) { $p = $l.Split("`t"); if ($p.Count -eq 2) { $cred[$p[0]] = $p[1] } }
}
$archivoTotp = Join-Path $dirSecretos 'admin-totp.txt'
if ($cred.ContainsKey('admin')) {
    $tarro = Join-Path $dirSecretos 'cookies-sim.txt'
    $json = @('-H', 'Content-Type: application/json', '--data-binary', '@-')
    try {
        $cuerpo = (@{ username = 'admin'; password = $cred['admin'] } | ConvertTo-Json -Compress)
        $r = Invoke-Curl "$base/api/auth/login" 'POST' $cuerpo ($json + @('-c', $tarro))
        $datos = $null; try { $datos = ($r.Cuerpo | ConvertFrom-Json).data } catch { }
        $pideMfa = ($null -ne $datos -and $datos.PSObject.Properties['mfa_required'] -and $datos.mfa_required)
        if ($r.Codigo -eq 200 -and -not $pideMfa) {
            # Primera vez: activar MFA con la sesión recién creada.
            $rs = Invoke-Curl "$base/api/auth/mfa/setup" 'POST' (@{ password = $cred['admin'] } | ConvertTo-Json -Compress) ($json + @('-b', $tarro))
            $secreto = ($rs.Cuerpo | ConvertFrom-Json).data.secret
            Write-ArchivoSinBom $archivoTotp $secreto
            $paso = Get-PasoTotp
            $re = Invoke-Curl "$base/api/auth/mfa/enable" 'POST' (@{ code = (Get-CodigoTotp $secreto $paso) } | ConvertTo-Json -Compress) ($json + @('-b', $tarro))
            Add-Resultado 'Activar MFA del admin (setup + enable)' ($rs.Codigo -eq 200 -and $re.Codigo -eq 200) "setup HTTP $($rs.Codigo), enable HTTP $($re.Codigo)"
            $secreto = $null
            Wait-PasoNuevo $paso
            $r = Invoke-Curl "$base/api/auth/login" 'POST' $cuerpo ($json + @('-c', $tarro))
            try { $datos = ($r.Cuerpo | ConvertFrom-Json).data } catch { $datos = $null }
        }
        $cuerpo = $null
        $sesionOk = $false
        if ($null -ne $datos -and $datos.PSObject.Properties['mfa_token'] -and (Test-Path $archivoTotp)) {
            $secreto = [System.IO.File]::ReadAllText($archivoTotp).Trim()
            $codigo = Get-CodigoTotp $secreto (Get-PasoTotp)
            $secreto = $null
            $rm = Invoke-Curl "$base/api/auth/login/mfa" 'POST' (@{ mfa_token = $datos.mfa_token; code = $codigo } | ConvertTo-Json -Compress) ($json + @('-c', $tarro))
            $sesionOk = ($rm.Codigo -eq 200)
            Add-Resultado 'Login admin con MFA (contraseña + TOTP)' $sesionOk "login HTTP $($r.Codigo), login/mfa HTTP $($rm.Codigo)"
        } else {
            Add-Resultado 'Login admin con MFA (contraseña + TOTP)' $false "login HTTP $($r.Codigo) sin mfa_token"
        }
        if ($sesionOk) {
            foreach ($ep in @('/api/auth/me', '/api/his/facilities', '/api/his/summary', '/api/his/stats')) {
                $r2 = Invoke-Curl "$base$ep" 'GET' $null @('-b', $tarro)
                $inst = Get-Cabecera $r2.Cabeceras 'X-Instance'
                $msg = ''
                if ($r2.Codigo -ne 200 -and $r2.Cuerpo -match '"msg"\s*:\s*"([^"]+)"') { $msg = " - $($Matches[1])" }
                Add-Resultado "GET $ep (sesión admin)" ($r2.Codigo -eq 200) "HTTP $($r2.Codigo) via $inst$msg"
            }
        }
    } finally { Remove-ArchivoSeguro $tarro }
    $cred = $null
} else { Add-Resultado 'Login admin' $false 'sin credenciales del seed en local\.secretos\usuarios.txt' }

# Reparto según los logs de acceso de uvicorn.
$c1 = @((Get-SalidaSim @('logs', '--no-color', 'backend-1')) -split "`n" | Where-Object { $_ -match '"(GET|POST) /api' }).Count
$c2 = @((Get-SalidaSim @('logs', '--no-color', 'backend-2')) -split "`n" | Where-Object { $_ -match '"(GET|POST) /api' }).Count
Add-Resultado 'Peticiones /api en logs (incluye health checks)' ($c1 -gt 0 -and $c2 -gt 0) "backend-1=$c1, backend-2=$c2"

$resultados | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host
$fallas = @($resultados | Where-Object { $_.Resultado -ne 'OK' }).Count

# ------------------------------------------------------------------ 7. Fin
Write-Paso '7/7 Fin'
if ($BajarAlTerminar) {
    Invoke-Sim @('down', '-v', '--remove-orphans')
    Write-Ok 'Simulación apagada y volúmenes borrados'
} else {
    Write-Info "Abre $base (advertencia de certificado: CA interna de Caddy). Usuarios: local\.secretos\usuarios.txt"
    Write-Info 'admin y coordinador deben configurar MFA al ingresar (APP_ENV=production).'
    Write-Info 'Apagar y borrar: .\simular.ps1 -Bajar'
}
if ($fallas -gt 0) { throw "$fallas prueba(s) fallaron" }
Write-Ok 'Todas las pruebas pasaron'
