<#
.SYNOPSIS
  Despliega SICNA en Amazon Lightsail (us-east-1) de punta a punta, o solo muestra el plan con precios.

.DESCRIPTION
  -SoloPlan   : muestra los recursos con sus bundles y precios REALES (get-bundles,
                get-relational-database-bundles, get-distribution-bundles) y sale SIN crear nada.
  -Confirmado : OBLIGATORIO para crear o cambiar recursos (no hay preguntas interactivas: lo ejecuta un
                agente después de que la persona responde "sí"). Sin él, el script muestra el plan y sale.

  Pasos (idempotente: lo que ya existe se reutiliza; los secretos no se rotan):
   1. Requisitos: CLI de AWS (se busca aunque no esté en el PATH), Docker linux/amd64, ssh/scp, sqlcmd.
   2. Plan y precios.
   3. Secretos locales en .secretos\ (ignorada por git) y par de llaves sicna-llave.
   4. Base PostgreSQL administrada sicna-pg (privada), instancia sicna-app (Ubuntu 24.04 + Docker),
      IP estática sicna-ip, firewall (80 abierto, 22 solo tu IP), distribución sicna-cdn.
   5. Imágenes linux/amd64 construidas aquí, docker save + gzip y copia por scp (sin ECR).
   6. En la instancia (SSH): archivos 0600, migraciones, arranque, seed --no-demo, BDHIS_PRUEBA y login
      de solo lectura sicna_his_ro.
   7. Prueba de humo por la URL de la distribución.

.EXAMPLE
  .\desplegar.ps1 -SoloPlan
  .\desplegar.ps1 -Confirmado
  .\desplegar.ps1 -Confirmado -OmitirImagenes      # solo vuelve a copiar compose/.env y reinicia
  .\desplegar.ps1 -Confirmado -RehacerHis          # vuelve a respaldar y restaurar BDHIS_PRUEBA (WITH REPLACE)
#>
[CmdletBinding()]
param(
    [switch]$SoloPlan,
    [switch]$Confirmado,
    [string]$Region = 'us-east-1',
    [string]$BundleInstancia = 'medium_3_0',
    [string]$BundleBase = 'micro_2_0',
    [string]$BundleDistribucion = 'small_1_0',
    [string]$Blueprint = 'ubuntu_24_04',
    [string]$BlueprintBase = 'postgres_18',
    [string]$ZonaDisponibilidad = 'us-east-1a',
    [string]$InstanciaSqlLocal = '.',
    [string]$BaseHis = 'BDHIS_PRUEBA',
    [switch]$OmitirHis,
    [switch]$RehacerHis,
    [switch]$OmitirImagenes,
    [int]$TimeoutMinutos = 40
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -Region $Region
$inicio = Get-Date
$N = $script:Nombres

# ------------------------------------------------------------------ 1. Requisitos
Write-Paso '1/9 Requisitos'
$identidad = Test-CredencialesAws
Write-Ok "CLI de AWS ($script:Aws): cuenta $($identidad.Account), identidad $($identidad.Arn)"
if ($identidad.Arn -match ':root$') { Write-Aviso 'Estás usando el usuario raíz; se recomienda el usuario IAM sicna-deploy.' }

if (-not $SoloPlan) {
    foreach ($c in @('docker', 'ssh.exe', 'scp.exe', 'curl.exe')) { if (-not (Test-Comando $c)) { throw "Falta '$c' (Docker Desktop / cliente OpenSSH de Windows / curl)." } }
    $r = Invoke-Externo -Programa 'docker' -Argumentos @('info', '--format', '{{.OSType}}/{{.Architecture}}')
    if ($r.Codigo -ne 0) { throw 'Docker no responde: abre Docker Desktop y espera a "Engine running".' }
    Write-Ok "Docker $($r.Salida.Trim()), OpenSSH y curl disponibles"
    if (-not (Test-Path (Join-Path $script:DirFront 'Dockerfile'))) { throw "No se encontró srs-front en $($script:DirFront)" }
    if (-not (Test-Path (Join-Path $script:DirToolsAws 'pg_bootstrap.py'))) { throw "No se encontró $($script:DirToolsAws) (se reutilizan sus herramientas)" }
    if (-not $OmitirHis) {
        if (-not (Test-Comando 'sqlcmd')) { throw 'Falta sqlcmd (para respaldar BDHIS_PRUEBA). Usa -OmitirHis para saltar ese paso.' }
        $r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSqlLocal, '-E', '-C', '-b', '-h', '-1', '-W', '-Q',
            "SET NOCOUNT ON; SELECT ISNULL(CAST(DB_ID(N'$BaseHis') AS varchar(10)), 'NULL') + '|' + CAST(SERVERPROPERTY('ProductMajorVersion') AS varchar(5)) + '|' + CAST(SERVERPROPERTY('EngineEdition') AS varchar(5))")
        if ($r.Codigo -ne 0) { throw "No se pudo conectar al SQL Server local '$InstanciaSqlLocal' con autenticación de Windows: $($r.Error)$($r.Salida)" }
        $partes = $r.Salida.Trim().Split('|')
        if ($partes[0] -eq 'NULL') { throw "La instancia '$InstanciaSqlLocal' no tiene la base $BaseHis." }
        if ([int]$partes[1] -gt 17) { throw "BDHIS_PRUEBA es de SQL Server $($partes[1]); el contenedor es SQL Server 2025 (17) y no restaura versiones mayores." }
        $comprimir = ([int]$partes[2] -ne 4)   # EngineEdition 4 = Express (no crea respaldos comprimidos)
        Write-Ok "SQL Server local '$InstanciaSqlLocal' tiene $BaseHis (versión mayor $($partes[1]))"
    }
}

# ------------------------------------------------------------------ 2. Plan
Write-Paso "2/9 Plan: recursos de Lightsail en $Region (precios de la API de Lightsail)"
$plan = Get-Plan -BundleInstancia $BundleInstancia -BundleBase $BundleBase -BundleDistribucion $BundleDistribucion
$existentes = @{
    Instancia    = Get-Instancia
    BaseDatos    = Get-BaseDatos
    Distribucion = Get-Distribucion
    IpEstatica   = Get-IpEstatica
    Llave        = Get-LlaveRemota
}
@(
    "Instancia     $($N.Instancia): blueprint $Blueprint, bundle $BundleInstancia, zona $ZonaDisponibilidad, solo IPv4, swap 2 GB, Docker + compose",
    "              contenedores: borde (Caddy :80), frontend, backend-1, backend-2, api-lb, sqlserver (SQL Server 2025 Express, 2 GB)",
    "IP estática   $($N.IpEstatica) asociada a $($N.Instancia) (origen estable de la distribución)",
    "Firewall      80/TCP abierto (el borde responde 403 a quien no sea CloudFront), 22/TCP solo tu IP pública /32, 443 cerrado",
    "Base          $($N.BaseDatos): $BlueprintBase, bundle $BundleBase, NO pública, base '$($script:DbNombre)', usuario maestro $($script:DbAdminUser)",
    "Distribución  $($N.Distribucion): bundle $BundleDistribucion, origen $($N.Instancia) por HTTP, sin caché salvo /_next/static/*,",
    "              reenvía todas las cabeceras (Host incluido), cookies y query strings; URL https://xxxx.cloudfront.net",
    "Llave SSH     $($N.Llave) (la privada solo en .secretos\sicna-llave.pem)",
    'Sin ECR, SSM, S3, CloudFormation ni EC2: las imágenes viajan por scp y los secretos quedan en .secretos\'
) | ForEach-Object { Write-Info $_ }
Write-Host ''
$total = Show-Plan $plan
foreach ($k in @('Instancia', 'BaseDatos', 'Distribucion', 'IpEstatica', 'Llave')) {
    $estado = if ($null -ne $existentes[$k]) { 'ya existe (se reutiliza)' } else { 'se crearía' }
    Write-Info ("{0,-13} {1,-12} {2}" -f $k, $N[$k], $estado)
}
Write-Info 'Transferencia: incluida en los bundles (instancia 4 TB, distribución 50 GB/mes); el exceso se cobra aparte.'

if ($SoloPlan) {
    Write-Host ''
    Write-Ok 'Solo plan: no se creó ni cambió nada.'
    return
}
if (-not $Confirmado) {
    Write-Host ''
    Write-Aviso 'No se creó nada. Para crear estos recursos vuelve a ejecutar con -Confirmado (después de que la persona responda "sí").'
    exit 2
}

# ------------------------------------------------------------------ 3. Secretos y llave SSH
Write-Paso '3/9 Secretos locales (.secretos\, no se muestran) y par de llaves'
$sec = Get-Secretos
if ($null -eq $existentes.Llave) {
    $kp = Invoke-Aws -Argumentos @('lightsail', 'create-key-pair', '--key-pair-name', $N.Llave, '--tags', "key=Proyecto,value=$($script:Proyecto)") -Json
    if (Test-Path -LiteralPath $script:ArchivoLlave) { Remove-ArchivoSeguro $script:ArchivoLlave }
    Write-ArchivoSinBom $script:ArchivoLlave (($kp.privateKeyBase64 -replace "`r", '').TrimEnd() + "`n")
    $kp = $null
    Set-AclSoloUsuario $script:ArchivoLlave 'R'
    Write-Ok "Par de llaves $($N.Llave) creado; privada en .secretos\sicna-llave.pem (solo tu usuario)"
} elseif (-not (Test-Path -LiteralPath $script:ArchivoLlave)) {
    throw "El par de llaves $($N.Llave) existe en Lightsail pero falta .secretos\sicna-llave.pem (Lightsail no la vuelve a entregar). Bórralo con borrar.ps1 o en la consola y repite."
} else { Write-Ok "Par de llaves $($N.Llave) ya existe (se usa .secretos\sicna-llave.pem)" }

# ------------------------------------------------------------------ 4. Base de datos (se crea primero: tarda más)
Write-Paso "4/9 PostgreSQL administrado $($N.BaseDatos)"
if ($null -eq $existentes.BaseDatos) {
    [void](Invoke-AwsJsonEntrada 'create-relational-database' @{
            relationalDatabaseName         = $N.BaseDatos
            availabilityZone               = $ZonaDisponibilidad
            relationalDatabaseBlueprintId  = $BlueprintBase
            relationalDatabaseBundleId     = $BundleBase
            masterDatabaseName             = $script:DbNombre
            masterUsername                 = $script:DbAdminUser
            masterUserPassword             = $sec['DB_ADMIN_PASSWORD']
            publiclyAccessible             = $false
            tags                           = @(@{ key = 'Proyecto'; value = $script:Proyecto })
        })
    Write-Ok "Creación de $($N.BaseDatos) iniciada (10-20 min; se espera más adelante)"
} else { Write-Ok "$($N.BaseDatos) ya existe (estado $($existentes.BaseDatos.state))" }

# ------------------------------------------------------------------ 5. Instancia, IP estática y firewall
Write-Paso "5/9 Instancia $($N.Instancia), IP estática y firewall"
$userData = @'
#!/bin/bash
# Preparacion de la instancia de SICNA (la ejecuta cloud-init como root una sola vez).
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo 'vm.swappiness=10' > /etc/sysctl.d/90-sicna.conf
sysctl --system >/dev/null
# Paquetes oficiales de Ubuntu: docker.io + plugin compose v2 (sin scripts de terceros).
apt-get -o DPkg::Lock::Timeout=900 update -y
apt-get -o DPkg::Lock::Timeout=900 install -y docker.io docker-compose-v2
systemctl enable --now docker
install -d -m 755 /opt/sicna /opt/sicna/app
install -d -m 700 /opt/sicna/env /opt/sicna/carga
touch /opt/sicna/.listo
'@
if ($null -eq $existentes.Instancia) {
    $archivoUd = New-ArchivoTemporal '.sh'
    try {
        Write-ArchivoSinBom $archivoUd ($userData -replace "`r", '')
        [void](Invoke-Aws -Argumentos @('lightsail', 'create-instances', '--instance-names', $N.Instancia, '--availability-zone', $ZonaDisponibilidad,
                '--blueprint-id', $Blueprint, '--bundle-id', $BundleInstancia, '--key-pair-name', $N.Llave, '--ip-address-type', 'ipv4',
                '--user-data', ('file://' + $archivoUd.Replace('\', '/')), '--tags', "key=Proyecto,value=$($script:Proyecto)") -Json)
    } finally { Remove-Item -LiteralPath $archivoUd -Force -ErrorAction SilentlyContinue }
    # Instancia nueva: la huella SSH anterior (si la IP estática se reutiliza) ya no sirve.
    Remove-Item -LiteralPath (Get-ArchivoKnownHosts) -Force -ErrorAction SilentlyContinue
    Write-Ok "Creación de $($N.Instancia) iniciada"
}
Wait-Condicion "Instancia $($N.Instancia) en estado running" -TimeoutSeg 900 -IntervaloSeg 10 -Condicion {
    $i = Get-Instancia; $script:EstadoEspera = if ($i) { $i.state.name } else { 'ausente' }; ($script:EstadoEspera -eq 'running')
}
$ip = Get-IpEstatica
if ($null -eq $ip) {
    [void](Invoke-Aws -Argumentos @('lightsail', 'allocate-static-ip', '--static-ip-name', $N.IpEstatica) -Json)
    $ip = Get-IpEstatica
    Write-Ok "IP estática $($N.IpEstatica) reservada: $($ip.ipAddress)"
}
if (-not $ip.isAttached) {
    [void](Invoke-Aws -Argumentos @('lightsail', 'attach-static-ip', '--static-ip-name', $N.IpEstatica, '--instance-name', $N.Instancia) -Json)
    $ip = Get-IpEstatica
    Write-Ok "IP estática asociada a $($N.Instancia)"
} elseif ($ip.attachedTo -ne $N.Instancia) { throw "La IP estática $($N.IpEstatica) está asociada a otro recurso ($($ip.attachedTo))" }
$ipPublica = $ip.ipAddress
$miIp = Get-IpPublicaLocal
Set-FirewallInstancia -IpSsh $miIp

# ------------------------------------------------------------------ 6. Distribución (se crea temprano: su dominio va en compose.env)
Write-Paso "6/9 Distribución $($N.Distribucion) (CloudFront)"
$dist = Get-Distribucion
if ($null -eq $dist) {
    $dist = (Invoke-AwsJsonEntrada 'create-distribution' @{
            distributionName       = $N.Distribucion
            origin                 = @{ name = $N.Instancia; regionName = $Region; protocolPolicy = 'http-only'; responseTimeout = 60; ipAddressType = 'ipv4' }
            defaultCacheBehavior   = @{ behavior = 'dont-cache' }
            cacheBehaviorSettings  = @{
                # Todas las cabeceras: Host, Origin y las de Next (RSC, Next-Action...) llegan al origen.
                # Con "all" CloudFront exige minimumTTL 0 y en la práctica no guarda caché.
                defaultTTL            = 0; minimumTTL = 0; maximumTTL = 31536000
                allowedHTTPMethods    = 'GET,HEAD,OPTIONS,PUT,PATCH,POST,DELETE'
                cachedHTTPMethods     = 'GET,HEAD'
                forwardedHeaders      = @{ option = 'all' }
                forwardedCookies      = @{ option = 'all' }
                forwardedQueryStrings = @{ option = $true }
            }
            cacheBehaviors         = @(@{ path = '/_next/static/*'; behavior = 'cache' })
            bundleId               = $BundleDistribucion
            ipAddressType          = 'dualstack'
            viewerMinimumTlsProtocolVersion = 'TLSv1.2_2021'
            tags                   = @(@{ key = 'Proyecto'; value = $script:Proyecto })
        }).distribution
    Write-Ok "Distribución creada: https://$($dist.domainName) (se despliega en 10-20 min)"
} else { Write-Ok "Distribución ya existe: https://$($dist.domainName) (estado $($dist.status))" }
$dominio = $dist.domainName
$url = "https://$dominio"

# ------------------------------------------------------------------ 7. Imágenes
$estadoDesp = Get-EstadoDespliegue
$dirCarga = Join-Path ([System.IO.Path]::GetTempPath()) ('sicna-carga-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $dirCarga | Out-Null
try {
    if ($OmitirImagenes -and $estadoDesp -and $estadoDesp.ImagenBackend) {
        $imagenBack = $estadoDesp.ImagenBackend; $imagenFront = $estadoDesp.ImagenFrontend
        Write-Paso "7/9 Se reutilizan las imágenes de la instancia ($imagenBack)"
        $archivosImg = @()
    } else {
        $tag = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
        $imagenBack = "sicna-back:$tag"; $imagenFront = "sicna-front:$tag"
        Write-Paso "7/9 Construyendo imágenes linux/amd64 (tag $tag) y empaquetándolas (docker save + gzip)"
        Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenBack, $script:DirBack)
        Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenFront, $script:DirFront)
        $archivosImg = @()
        foreach ($par in @(@('backend', $imagenBack), @('frontend', $imagenFront))) {
            $tar = Join-Path $dirCarga "imagen-$($par[0]).tar"
            Invoke-Docker @('save', '-o', $tar, $par[1])
            $gz = "$tar.gz"
            $entrada = [System.IO.File]::OpenRead($tar)
            try {
                $salida = [System.IO.File]::Create($gz)
                try {
                    $z = New-Object System.IO.Compression.GZipStream($salida, [System.IO.Compression.CompressionLevel]::Optimal)
                    try { $entrada.CopyTo($z) } finally { $z.Dispose() }
                } finally { $salida.Dispose() }
            } finally { $entrada.Dispose() }
            Remove-Item -LiteralPath $tar -Force
            $archivosImg += $gz
            Write-Ok ("{0}: {1:N0} MB comprimida" -f $par[1], ((Get-Item -LiteralPath $gz).Length / 1MB))
        }
    }

    # Rangos de CloudFront para el borde (se regeneran en cada despliegue).
    $rangos = Get-RangosCloudFront
    $dirRangos = Join-Path $dirCarga 'rangos'
    Write-ArchivosRangos -Directorio $dirRangos -Rangos $rangos.Rangos -Fuente $rangos.Fuente
    Write-Ok "Rangos CLOUDFRONT_ORIGIN_FACING: $($rangos.V4) IPv4 + $($rangos.V6) IPv6 ($($rangos.Fuente))"

    # ------------------------------------------------------------------ 8. Instancia por SSH
    Write-Paso "8/9 Preparando $($N.Instancia) ($ipPublica) por SSH"
    Wait-Condicion 'SSH disponible y cloud-init terminado (Docker instalado)' -TimeoutSeg 900 -IntervaloSeg 15 -Condicion {
        $script:EstadoEspera = 'esperando SSH/cloud-init'; Test-SshListo $ipPublica
    }
    $sub = '/tmp/sicna-subida'
    [void](Invoke-Ssh -Ip $ipPublica -Comando "rm -rf $sub && install -d -m 700 $sub $sub/env")

    # Archivos de entorno 0600: se escriben en temporales locales, viajan por scp y se borran.
    $db = Get-BaseDatos
    if ($null -eq $db) { throw "No existe $($N.BaseDatos)" }
    Wait-Condicion "Base $($N.BaseDatos) disponible" -TimeoutSeg ($TimeoutMinutos * 60) -IntervaloSeg 30 -Condicion {
        $d = Get-BaseDatos; $script:EstadoEspera = if ($d) { $d.state } else { 'ausente' }; ($script:EstadoEspera -eq 'available')
    }
    $db = Get-BaseDatos
    $dbHost = $db.masterEndpoint.address
    if (-not $dbHost) { throw "La base $($N.BaseDatos) no tiene endpoint todavía" }
    Write-Ok "Endpoint privado de la base: $dbHost"
    $envs = @{
        'back.env'    = @("JWT_SECRET=$($sec['JWT_SECRET'])", "AUDIT_CHAIN_KEY=$($sec['AUDIT_CHAIN_KEY'])", "MFA_ENCRYPTION_KEY=$($sec['MFA_ENCRYPTION_KEY'])",
            "DB_HOST=$dbHost", "DB_PASSWORD=$($sec['DB_PASSWORD'])", "MSSQL_PASSWORD=$($sec['MSSQL_PASSWORD'])")
        'compose.env' = @("IMAGEN_BACKEND=$imagenBack", "IMAGEN_FRONTEND=$imagenFront", "SICNA_HOST_PUBLICO=$dominio")
        'mssql.env'   = @("MSSQL_SA_PASSWORD=$($sec['MSSQL_SA_PASSWORD'])")
        'admin.env'   = @("DB_ADMIN_USER=$($script:DbAdminUser)", "DB_ADMIN_PASSWORD=$($sec['DB_ADMIN_PASSWORD'])")
    }
    $dirEnv = Join-Path $dirCarga 'env'
    New-Item -ItemType Directory -Path $dirEnv | Out-Null
    try {
        foreach ($k in $envs.Keys) { Write-ArchivoLf (Join-Path $dirEnv $k) $envs[$k] }
        Copy-Scp -Ip $ipPublica -Origen @(Get-ChildItem -LiteralPath $dirEnv -File | ForEach-Object { $_.FullName }) -Destino "$sub/env/"
    } finally { Get-ChildItem -LiteralPath $dirEnv -File | ForEach-Object { Remove-ArchivoSeguro $_.FullName } }
    $envs = $null

    # Compose, Caddyfiles, sicna.sh y herramientas (las de AWS se reutilizan tal cual).
    $dirApp = Join-Path $dirCarga 'app'
    New-Item -ItemType Directory -Path $dirApp, (Join-Path $dirApp 'bin'), (Join-Path $dirApp 'tools') | Out-Null
    foreach ($f in @('docker-compose.lightsail.yml', 'Caddyfile.borde', 'Caddyfile.api-lb')) { Copy-Item -LiteralPath (Join-Path $script:DirCompose $f) -Destination $dirApp }
    Copy-Item -LiteralPath (Join-Path $script:DirCompose 'bin\sicna.sh') -Destination (Join-Path $dirApp 'bin')
    Copy-Item -LiteralPath (Join-Path $script:DirCompose 'tools\mssql_restaurar.py') -Destination (Join-Path $dirApp 'tools')
    foreach ($f in @('pg_bootstrap.py', 'mssql_admin.py')) { Copy-Item -LiteralPath (Join-Path $script:DirToolsAws $f) -Destination (Join-Path $dirApp 'tools') }
    Copy-Item -LiteralPath $dirRangos -Destination $dirApp -Recurse
    Copy-Scp -Ip $ipPublica -Origen @($dirApp) -Destino "$sub/" -Recursivo
    if ($archivosImg.Count -gt 0) {
        Write-Info 'Copiando imágenes por scp (puede tardar unos minutos según tu subida)...'
        Copy-Scp -Ip $ipPublica -Origen $archivosImg -Destino "$sub/"
        Write-Ok 'Imágenes copiadas'
    }
    $instalar = @(
        'set -euo pipefail',
        "sub=$sub",
        'sudo install -d -m 755 /opt/sicna/app',
        'sudo install -d -m 700 /opt/sicna/env /opt/sicna/carga',
        # Saltos CRLF -> LF por si git en Windows los convirtió.
        'sudo find "$sub/app" -type f \( -name "*.sh" -o -name "*.py" -o -name "*.yml" -o -name "Caddyfile*" -o -name "*.caddy" \) -exec sed -i "s/\r$//" {} +',
        'sudo rm -rf /opt/sicna/app/rangos && sudo cp -r "$sub/app/." /opt/sicna/app/',
        'sudo chown -R root:root /opt/sicna/app && sudo chmod -R go-w /opt/sicna/app && sudo chmod 755 /opt/sicna/app/bin/sicna.sh',
        'for f in "$sub"/env/*.env; do sudo sed -i "s/\r$//" "$f"; sudo install -m 600 -o root -g root "$f" /opt/sicna/env/; done',
        'shopt -s nullglob; for f in "$sub"/imagen-*.tar.gz; do sudo mv -f "$f" /opt/sicna/carga/; done',
        'shred -u "$sub"/env/*.env 2>/dev/null || rm -f "$sub"/env/*.env',
        'rm -rf "$sub/app"',
        'echo "archivos instalados en /opt/sicna (env 0600)"'
    ) -join "`n"
    [void](Invoke-Ssh -Ip $ipPublica -Comando $instalar)

    Invoke-SicnaRemoto $ipPublica 'preparar'
    Save-EstadoDespliegue ([pscustomobject]@{ ImagenBackend = $imagenBack; ImagenFrontend = $imagenFront; Dominio = $dominio; IpPublica = $ipPublica; Fecha = (Get-Date).ToString('s') })
    Invoke-SicnaRemoto $ipPublica 'sqlserver'
    Invoke-SicnaRemoto $ipPublica 'migrar'
    Invoke-SicnaRemoto $ipPublica 'arrancar'
    Invoke-SicnaRemoto $ipPublica 'sembrar'
    $nuevos = Invoke-SshCapturado -Ip $ipPublica -Comando 'if sudo test -f /opt/sicna/env/usuarios-nuevos.txt; then sudo cat /opt/sicna/env/usuarios-nuevos.txt; fi'
    if ($nuevos.Trim()) {
        Write-ArchivoLf $script:ArchivoUsuarios @($nuevos -split "`r?`n" | Where-Object { $_ -and $_ -notmatch '^#' })
        [void](Invoke-Ssh -Ip $ipPublica -Comando 'sudo shred -u /opt/sicna/env/usuarios-nuevos.txt')
        Write-Ok 'Contraseñas iniciales guardadas en .secretos\usuarios.txt y borradas de la instancia'
    } else { Write-Ok 'Los usuarios ya existían (contraseñas en .secretos\usuarios.txt de un despliegue anterior)' }
    $nuevos = $null

    # ------------------------------------------------------------------ 8b. BDHIS_PRUEBA
    if (-not $OmitirHis) {
        Write-Paso "8b/9 $BaseHis -> SQL Server 2025 Express en la instancia (respaldo local, scp, RESTORE, login de solo lectura)"
        $yaRestaurada = (Invoke-Ssh -Ip $ipPublica -Comando 'sudo test -f /opt/sicna/env/.his-restaurada' -PermitirFallo) -eq 0
        if ($yaRestaurada -and -not $RehacerHis) {
            Write-Ok "$BaseHis ya estaba restaurada (usa -RehacerHis para repetir)"
        } else {
            $cuentaServicio = $null
            $servicio = if ($InstanciaSqlLocal -match '\\(.+)$') { 'MSSQL$' + $Matches[1] } else { 'MSSQLSERVER' }
            $cuentaServicio = (Get-CimInstance Win32_Service -Filter "Name='$servicio'").StartName
            if (-not $cuentaServicio) { throw "No se encontró el servicio $servicio" }
            $dirBak = Join-Path ([System.IO.Path]::GetTempPath()) ('sicna-bak-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
            New-Item -ItemType Directory -Path $dirBak | Out-Null
            try {
                $r = Invoke-Externo -Programa 'icacls' -Argumentos @($dirBak, '/grant', "${cuentaServicio}:(OI)(CI)M")
                if ($r.Codigo -ne 0) { throw "No se pudo dar permiso a $cuentaServicio sobre ${dirBak}: $($r.Salida)" }
                $bak = Join-Path $dirBak "$BaseHis.bak"
                $opciones = 'COPY_ONLY, INIT, FORMAT, CHECKSUM, STATS = 50'
                if ($comprimir) { $opciones = "COMPRESSION, $opciones" }
                $r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSqlLocal, '-E', '-C', '-b', '-Q', "BACKUP DATABASE [$BaseHis] TO DISK = N'$bak' WITH $opciones")
                if ($r.Codigo -ne 0) { throw "BACKUP falló: $($r.Salida) $($r.Error)" }
                Write-Ok ("Respaldo COPY_ONLY de {0:N1} MB" -f ((Get-Item -LiteralPath $bak).Length / 1MB))
                Copy-Scp -Ip $ipPublica -Origen @($bak) -Destino "$sub/"
            } finally { Remove-Item -LiteralPath $dirBak -Recurse -Force -ErrorAction SilentlyContinue }
            [void](Invoke-Ssh -Ip $ipPublica -Comando "sudo mv -f $sub/$BaseHis.bak /opt/sicna/carga/$BaseHis.bak")
            if ($RehacerHis -and $yaRestaurada) {
                Write-Aviso "Se reemplaza $BaseHis (RESTORE WITH REPLACE)"
                Invoke-SicnaRemoto $ipPublica 'his-restaurar --reemplazar'
            } else {
                Invoke-SicnaRemoto $ipPublica 'his-restaurar'
            }
            Invoke-SicnaRemoto $ipPublica 'his-login'
            [void](Invoke-Ssh -Ip $ipPublica -Comando "sudo rm -f /opt/sicna/carga/$BaseHis.bak && sudo touch /opt/sicna/env/.his-restaurada")
            Write-Ok "$BaseHis restaurada; la app la lee con sicna_his_ro (solo db_datareader). El .bak se borró de la instancia y de tu PC."
        }
    }
    [void](Invoke-Ssh -Ip $ipPublica -Comando "rm -rf $sub")
} finally {
    Remove-Item -LiteralPath $dirCarga -Recurse -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------ 9. Prueba de humo
Write-Paso "9/9 Prueba de humo por $url"
Wait-Condicion "Distribución $($N.Distribucion) desplegada" -TimeoutSeg ($TimeoutMinutos * 60) -IntervaloSeg 30 -Condicion {
    $d = Get-Distribucion; $script:EstadoEspera = if ($d) { $d.status } else { 'ausente' }; ($script:EstadoEspera -eq 'Deployed')
}
$listo = $false
for ($i = 0; $i -lt 30 -and -not $listo; $i++) { $r = Invoke-Curl "$url/api"; if ($r.Codigo -eq 200) { $listo = $true } else { Start-Sleep -Seconds 10 } }

$resultados = New-Object System.Collections.ArrayList
function Add-Resultado([string]$Prueba, [bool]$Ok, [string]$Detalle) {
    [void]$resultados.Add([pscustomobject]@{ Prueba = $Prueba; Resultado = $(if ($Ok) { 'OK' } else { 'FALLA' }); Detalle = $Detalle })
}
$r = Invoke-Curl "$url/login"
Add-Resultado 'GET /login (HTTPS por la distribución)' ($r.Codigo -eq 200) "HTTP $($r.Codigo); HSTS: $([bool](Get-Cabecera $r.Cabeceras 'Strict-Transport-Security'))"
$b = Test-BalanceoApi -Base $url -Veces 12
$txt = ($b.Vistas.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', '
Add-Resultado 'GET /api x12 (X-Instance alterna)' ($b.No200 -eq 0 -and $b.Alterna) "no-200: $($b.No200); $txt; secuencia $($b.Secuencia)"
$r = Invoke-Curl "http://$ipPublica/api" 'GET' $null @() 10
Add-Resultado 'Acceso directo a la IP estática (sin CloudFront)' ($r.Codigo -eq 403) "HTTP $($r.Codigo) (se espera 403)"
$r = Invoke-Curl "http://$dominio/login" 'GET' $null @() 20
$loc = Get-Cabecera $r.Cabeceras 'Location'
Add-Resultado 'HTTP de la distribución redirige a HTTPS' ($r.Codigo -in @(301, 302, 307, 308) -and $loc -match '^https://') "HTTP $($r.Codigo) $loc"
$hisOk = $true
try { Invoke-SicnaRemoto $ipPublica 'his-verificar' } catch { $hisOk = $false }
if (-not $OmitirHis) { Add-Resultado 'HIS: lectura con sicna_his_ro y escritura rechazada' $hisOk 'sicna.sh his-verificar' }
$resultados | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host
$fallas = @($resultados | Where-Object { $_.Resultado -ne 'OK' }).Count

$minutos = [Math]::Round(((Get-Date) - $inicio).TotalMinutes, 0)
Write-Host ''
Write-Host "SICNA desplegado en $minutos min:  $url" -ForegroundColor Green
Write-Info "Contraseñas iniciales de admin / coordinador / usuario: $($script:ArchivoUsuarios)"
Write-Info 'admin y coordinador deben configurar MFA (app autenticadora) en el primer ingreso.'
Write-Info ("Costo: ~US$ {0:N2}/mes (~US$ {1:N2}/día) mientras exista, encendido o detenido." -f $total, ($total * 24 / 730))
Write-Info 'Estado: .\estado.ps1   Apagar: .\apagar.ps1   Encender: .\encender.ps1   Borrar todo: .\borrar.ps1 -Confirmado'
if ($fallas -gt 0) { throw "$fallas prueba(s) de humo fallaron (ver tabla)" }
Write-Ok 'Todas las pruebas de humo pasaron'
