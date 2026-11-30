<#
.SYNOPSIS
    Activa (una sola vez) la verificación en dos pasos (TOTP) del usuario 'coordinador' en el despliegue de
    SICNA en AWS, para que la prueba de carga pueda iniciar sesión sin un celular.

.DESCRIPTION
    Usa solo la API pública (URL de CloudFront), como lo haría un usuario desde el navegador:
      1. Lee la contraseña inicial de SSM /sicna/usuarios/coordinador.
      2. POST /api/auth/login  -> sesión (MFA aún no activo).
      3. POST /api/auth/mfa/setup (confirma la contraseña) -> clave TOTP (base32).
      4. Guarda la clave en SSM SecureString /sicna/usuarios/coordinador-totp ANTES de activar
         (si algo falla después, la próxima corrida genera una clave nueva y la sobrescribe).
      5. POST /api/auth/mfa/enable con el código TOTP calculado -> códigos de respaldo, que se guardan en
         SSM SecureString /sicna/usuarios/coordinador-recuperacion.
      6. Verifica un login completo: contraseña + TOTP (POST /api/auth/login/mfa) y GET /api/auth/me.

    Idempotente: si el coordinador ya tiene MFA y la clave está en SSM, solo verifica el login.
    Nunca imprime contraseñas, claves TOTP, códigos ni cookies. No toca la cuenta 'admin'.

.EXAMPLE
    .\activar-mfa-coordinador.ps1
    .\activar-mfa-coordinador.ps1 -SinVerificar
#>
[CmdletBinding()]
param(
    [string]$NombrePila = 'sicna',
    [string]$Region = 'us-east-2',
    [string]$Usuario = 'coordinador',
    [string]$Url = '',
    [switch]$SinVerificar
)

$ErrorActionPreference = 'Stop'
$rutaAws = 'C:\Program Files\Amazon\AWSCLIV2'
if ((Test-Path $rutaAws) -and ($env:PATH -notlike "*$rutaAws*")) { $env:PATH = "$env:PATH;$rutaAws" }
. (Join-Path $PSScriptRoot '..\..\..\deploy\aws\scripts\comunes.ps1')
. (Join-Path $PSScriptRoot 'cliente-api.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region

if ($Usuario -eq 'admin') { throw "Este script no se usa con la cuenta 'admin' (su MFA ya está en el celular del administrador)." }
$ssmClave = "usuarios/$Usuario"
$ssmTotp = "usuarios/$Usuario-totp"
$ssmRecuperacion = "usuarios/$Usuario-recuperacion"

Write-Paso "Activar MFA de '$Usuario' en el despliegue de AWS"
[void](Test-CredencialesAws)
if (-not $Url) {
    $salidas = Get-SalidasPila
    if ($null -eq $salidas -or -not $salidas['UrlPublica']) { throw "No se encontró la pila '$NombrePila' en $Region (salida UrlPublica)." }
    $Url = $salidas['UrlPublica']
}
$Url = $Url.TrimEnd('/')
Write-Info "API: $Url/api"

$clave = Get-ParametroSsm $ssmClave -Descifrar
$hayTotpEnSsm = Test-ParametroSsm $ssmTotp

$api = New-ClienteApi -Base $Url
try {
    $r = Invoke-Api $api 'POST' '/api/auth/login' @{ username = $Usuario; password = $clave }
    if ($r.Codigo -ne 200) { throw "Login de '$Usuario' respondió HTTP $($r.Codigo): $(Get-MensajeApi $r)" }
    $pideMfa = ($null -ne $r.Json -and $r.Json.data -and $r.Json.data.PSObject.Properties['mfa_required'] -and $r.Json.data.mfa_required)

    if ($pideMfa) {
        if (-not $hayTotpEnSsm) {
            throw ("'$Usuario' ya tiene MFA activo pero su clave no está en SSM ($(Get-NombreSsm $ssmTotp)). " +
                'Un administrador debe restablecer su MFA desde la gestión de usuarios y luego se vuelve a ejecutar este script.')
        }
        Write-Ok "'$Usuario' ya tiene MFA activo y la clave está en SSM: no se cambia nada"
    } else {
        Write-Ok "Login de '$Usuario' correcto (sin MFA todavía, X-Instance: $($r.Instancia))"
        $rs = Invoke-Api $api 'POST' '/api/auth/mfa/setup' @{ password = $clave }
        if ($rs.Codigo -ne 200) { throw "POST /api/auth/mfa/setup respondió HTTP $($rs.Codigo): $(Get-MensajeApi $rs)" }
        $secreto = [string]$rs.Json.data.secret
        if ($secreto -notmatch '^[A-Z2-7]+=*$') { throw 'La respuesta de /mfa/setup no trae una clave base32 válida' }
        Set-ParametroSeguro -Relativo $ssmTotp -Valor $secreto -Descripcion "SICNA: clave TOTP (base32) de $Usuario para la prueba de carga"
        Write-Ok 'Clave TOTP guardada en SSM (no se muestra)'

        $paso = Wait-PasoTotpHolgado
        $re = Invoke-Api $api 'POST' '/api/auth/mfa/enable' @{ code = (Get-CodigoTotp $secreto $paso) }
        if ($re.Codigo -ne 200) { throw "POST /api/auth/mfa/enable respondió HTTP $($re.Codigo): $(Get-MensajeApi $re)" }
        $codigos = @($re.Json.data.recovery_codes)
        Set-ParametroSeguro -Relativo $ssmRecuperacion -Valor ($codigos -join "`n") -Descripcion "SICNA: códigos de respaldo del MFA de $Usuario"
        Write-Ok "MFA activado; $($codigos.Count) códigos de respaldo guardados en SSM (no se muestran)"
        $codigos = $null; $secreto = $null
        # Se usó el periodo $paso: el siguiente login debe usar uno posterior (el backend no reutiliza pasos).
        Wait-PasoNuevo $paso
    }

    if (-not $SinVerificar) {
        Write-Paso 'Verificar login completo (contraseña + TOTP) por la API pública'
        $v = Test-LoginConTotp -Base $Url -Usuario $Usuario -Clave $clave -Secreto (Get-ParametroSsm $ssmTotp -Descifrar)
        if (-not $v.Ok) { throw "La verificación del login con TOTP falló: $($v.Detalle)" }
        Write-Ok $v.Detalle
    }
} finally {
    $clave = $null
    $api.Cliente.Dispose()
}
Write-Ok "Listo. Parámetros: $(Get-NombreSsm $ssmTotp) y $(Get-NombreSsm $ssmRecuperacion) (SecureString)"
