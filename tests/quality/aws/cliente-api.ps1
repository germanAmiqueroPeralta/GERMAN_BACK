# Cliente mínimo de la API de SICNA y TOTP (RFC 6238) para los scripts de tests/quality/aws (PowerShell 5.1+).
# Se carga con:  . (Join-Path $PSScriptRoot 'cliente-api.ps1')
# Nunca imprime contraseñas, claves TOTP, códigos ni cookies.

Add-Type -AssemblyName System.Net.Http

function New-ClienteApi {
    <# HttpClient con su propio tarro de cookies (las cookies Secure de producción viajan por HTTPS). #>
    param([Parameter(Mandatory)][string]$Base)
    $manejador = New-Object System.Net.Http.HttpClientHandler
    $manejador.CookieContainer = New-Object System.Net.CookieContainer
    $manejador.UseCookies = $true
    $manejador.AllowAutoRedirect = $false
    $cliente = New-Object System.Net.Http.HttpClient($manejador)
    $cliente.Timeout = [TimeSpan]::FromSeconds(60)
    [void]$cliente.DefaultRequestHeaders.UserAgent.ParseAdd('sicna-prueba-carga/1.0')
    [void]$cliente.DefaultRequestHeaders.Accept.ParseAdd('application/json')
    return [pscustomobject]@{ Base = $Base.TrimEnd('/'); Cliente = $cliente }
}

function Invoke-Api {
    <# Devuelve @{ Codigo; Json; Instancia } sin lanzar excepción por códigos 4xx/5xx. #>
    param([Parameter(Mandatory)]$Api, [Parameter(Mandatory)][string]$Metodo, [Parameter(Mandatory)][string]$Ruta, $Cuerpo = $null)
    $msg = New-Object System.Net.Http.HttpRequestMessage((New-Object System.Net.Http.HttpMethod($Metodo)), ($Api.Base + $Ruta))
    if ($null -ne $Cuerpo) {
        $json = ConvertTo-Json $Cuerpo -Compress -Depth 5
        $msg.Content = New-Object System.Net.Http.StringContent($json, [System.Text.Encoding]::UTF8, 'application/json')
        $json = $null
    }
    try {
        $resp = $Api.Cliente.SendAsync($msg).GetAwaiter().GetResult()
        $texto = $resp.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        $datos = $null
        try { $datos = $texto | ConvertFrom-Json } catch { }
        $inst = $null
        $vals = $null
        if ($resp.Headers.TryGetValues('X-Instance', [ref]$vals)) { $inst = @($vals)[0] }
        return [pscustomobject]@{ Codigo = [int]$resp.StatusCode; Json = $datos; Instancia = $inst }
    } finally { $msg.Dispose() }
}

function Get-MensajeApi($Respuesta) {
    if ($null -ne $Respuesta.Json) {
        foreach ($k in @('msg', 'message', 'detail')) {
            if ($Respuesta.Json.PSObject.Properties[$k]) { return [string]$Respuesta.Json.$k }
        }
    }
    return "HTTP $($Respuesta.Codigo)"
}

function Get-CodigoTotp([string]$Secreto, [long]$Paso) {
    <# TOTP RFC 6238 (HMAC-SHA1, 6 dígitos, 30 s), igual que src/core/security/totp.py. #>
    $alfabeto = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
    $bits = New-Object System.Text.StringBuilder
    foreach ($c in $Secreto.ToUpper().Replace(' ', '').TrimEnd('=').ToCharArray()) {
        $v = $alfabeto.IndexOf($c)
        if ($v -lt 0) { throw 'La clave TOTP no es base32 válida' }
        [void]$bits.Append([Convert]::ToString($v, 2).PadLeft(5, '0'))
    }
    $b = $bits.ToString()
    $clave = New-Object byte[] ([Math]::Floor($b.Length / 8))
    for ($i = 0; $i -lt $clave.Length; $i++) { $clave[$i] = [Convert]::ToByte($b.Substring($i * 8, 8), 2) }
    $contador = [BitConverter]::GetBytes([long]$Paso)
    if ([BitConverter]::IsLittleEndian) { [Array]::Reverse($contador) }
    $hmac = New-Object System.Security.Cryptography.HMACSHA1 (, $clave)
    try { $h = $hmac.ComputeHash($contador) } finally { $hmac.Dispose() }
    $o = $h[$h.Length - 1] -band 0x0F
    $v = (([int]$h[$o] -band 0x7F) -shl 24) -bor ([int]$h[$o + 1] -shl 16) -bor ([int]$h[$o + 2] -shl 8) -bor [int]$h[$o + 3]
    return ($v % 1000000).ToString('000000')
}

function Get-PasoTotp { return [long][Math]::Floor(([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) / 30) }

function Wait-PasoNuevo([long]$Usado) { while ((Get-PasoTotp) -le $Usado) { Start-Sleep -Seconds 1 } }

function Wait-PasoTotpHolgado {
    <# Si quedan menos de 5 s del periodo actual, espera al siguiente. Devuelve el paso a usar. #>
    $seg = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() % 30
    if ($seg -ge 25) { Start-Sleep -Seconds (31 - $seg) }
    return Get-PasoTotp
}

function Test-LoginConTotp {
    <# Login completo (contraseña + TOTP) en una sesión nueva; luego GET /api/auth/me y GET /api x10 para ver las réplicas. #>
    param([string]$Base, [string]$Usuario, [string]$Clave, [string]$Secreto)
    $api = New-ClienteApi -Base $Base
    try {
        $r = Invoke-Api $api 'POST' '/api/auth/login' @{ username = $Usuario; password = $Clave }
        if ($r.Codigo -ne 200) { return @{ Ok = $false; Detalle = "login HTTP $($r.Codigo): $(Get-MensajeApi $r)" } }
        if (-not ($r.Json.data.PSObject.Properties['mfa_token'])) { return @{ Ok = $false; Detalle = 'el login no pidió el segundo paso (¿MFA inactivo?)' } }
        $token = $r.Json.data.mfa_token
        $rm = $null
        for ($intento = 1; $intento -le 2; $intento++) {
            $paso = Wait-PasoTotpHolgado
            $rm = Invoke-Api $api 'POST' '/api/auth/login/mfa' @{ mfa_token = $token; code = (Get-CodigoTotp $Secreto $paso) }
            if ($rm.Codigo -eq 200) { break }
            # Código de un periodo ya usado: se espera al siguiente y se reintenta una vez.
            if ($rm.Codigo -eq 401 -and $intento -eq 1 -and (Get-MensajeApi $rm) -match 'codigo') { Wait-PasoNuevo $paso; continue }
            break
        }
        if ($rm.Codigo -ne 200) { return @{ Ok = $false; Detalle = "login/mfa HTTP $($rm.Codigo): $(Get-MensajeApi $rm)" } }
        $me = Invoke-Api $api 'GET' '/api/auth/me'
        if ($me.Codigo -ne 200) { return @{ Ok = $false; Detalle = "GET /api/auth/me HTTP $($me.Codigo): $(Get-MensajeApi $me)" } }
        $mfaOk = $me.Json.data.PSObject.Properties['mfa_enabled'] -and $me.Json.data.mfa_enabled
        $vistas = @{}
        for ($i = 0; $i -lt 10; $i++) {
            $x = Invoke-Api $api 'GET' '/api/his/stats'
            $k = if ($x.Instancia) { "$($x.Instancia)/$($x.Codigo)" } else { "sin-cabecera/$($x.Codigo)" }
            $vistas[$k] = 1 + [int]$vistas[$k]
        }
        $txt = ($vistas.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', '
        [void](Invoke-Api $api 'POST' '/api/auth/logout')
        return @{ Ok = $true; Detalle = "login + TOTP HTTP 200; /auth/me HTTP 200 (mfa_enabled=$mfaOk); GET /api/his/stats x10 -> $txt" }
    } finally { $api.Cliente.Dispose() }
}
