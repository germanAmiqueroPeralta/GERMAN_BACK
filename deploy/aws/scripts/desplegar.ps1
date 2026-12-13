<#
.SYNOPSIS
  Despliega SICNA en AWS de punta a punta (CloudFormation + N EC2 con Docker Compose + ALB + Redis + RDS).

.DESCRIPTION
  1. Verifica requisitos (CLI de AWS con credenciales, Docker linux/amd64, sqlcmd y BDHIS_PRUEBA local).
  2. Muestra los recursos y el costo mensual estimado y pide confirmación (S/N) ANTES de crear nada.
  3. Genera los secretos y los guarda en SSM Parameter Store (SecureString, /sicna/...).
  4. Construye las imágenes (linux/amd64), crea/actualiza la pila y sube las imágenes a ECR.
  5. En las EC2 (SSM Run Command): prepara todas; en app-a crea el rol sicna_app, migra y corre el seed
     --no-demo (las contraseñas iniciales quedan en /sicna/usuarios/*); arranca los contenedores en todas.
  6. Respalda BDHIS_PRUEBA del SQL Server local, lo sube a S3, lo restaura en la RDS SQL Server y
     crea el login de solo lectura sicna_his_ro (db_datareader).
  7. Prueba de humo contra la URL de CloudFront.
  Se puede volver a ejecutar: actualiza la pila y las imágenes y no rota los secretos existentes.

.EXAMPLE
  .\desplegar.ps1
  .\desplegar.ps1 -OmitirHis            # sin restaurar BDHIS_PRUEBA
  .\desplegar.ps1 -RehacerRespaldoHis   # vuelve a generar y subir el .bak (la RDS solo restaura si la base no existe)
  .\desplegar.ps1 -SoloPlan                                          # 3 x t3.small con 1 backend c/u (por defecto)
  .\desplegar.ps1 -TipoInstanciaApp m7i-flex.large -ReplicasBackend 4 -SoloPlan   # 4 réplicas por EC2 (12 en total)
  .\desplegar.ps1 -CantidadServidores 2 -SoloPlan                    # solo 2 EC2 detrás del ALB
  .\desplegar.ps1 -TipoInstanciaApp t3.micro -ReplicasBackend 2 -SoloPlan   # volver a la configuración mínima
#>
[CmdletBinding()]
param(
    [string]$NombrePila = 'sicna',
    [string]$Region = 'us-east-2',
    # EC2 de la aplicación detrás del ALB (app-a, app-b[, app-c]); todas iguales.
    [ValidateSet(2, 3)][int]$CantidadServidores = 3,
    # Tipo de la EC2 de la aplicación (tipos x86_64 del plan gratuito; ver $TiposInstanciaApp en comunes.ps1).
    # Cambiarlo REEMPLAZA la EC2 (se pierde el volumen de evidencias; las RDS no se tocan).
    [ValidateSet('t3.micro', 't3.small', 't8i.micro', 't8i.small', 'c7i-flex.large', 'm7i-flex.large')]
    [string]$TipoInstanciaApp = 't3.small',
    # Réplicas del backend POR EC2 (backend-1..backend-N): ALB, api-lb y docker compose.
    [ValidateRange(1, 6)][int]$ReplicasBackend = 1,
    [string]$InstanciaSqlLocal = '.',
    [string]$BaseHis = 'BDHIS_PRUEBA',
    [switch]$OmitirHis,
    [switch]$RehacerRespaldoHis,
    [switch]$OmitirImagenes,
    # No crear la réplica de lectura de PostgreSQL (si la cuenta no la permite o para ahorrar ~US$ 14/mes).
    [switch]$SinReplica,
    # Muestra recursos y costos y termina sin crear nada.
    [switch]$SoloPlan,
    # Obligatorio para crear: la persona ya aceptó el plan (no hay pregunta interactiva).
    [switch]$Confirmado
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region

$inicio = Get-Date
$maxReplicas = $script:TiposInstanciaApp[$TipoInstanciaApp].MaxReplicas
if ($ReplicasBackend -gt $maxReplicas) { throw "$TipoInstanciaApp ($($script:TiposInstanciaApp[$TipoInstanciaApp].Ram)) admite hasta $maxReplicas réplicas; pediste $ReplicasBackend." }
$replicasTxt = (1..$ReplicasBackend | ForEach-Object { "backend-$_" }) -join ', '
$servidores = @('a', 'b', 'c')[0..($CantidadServidores - 1)]
$totalReplicas = $CantidadServidores * $ReplicasBackend

# ------------------------------------------------------------------ 1. Requisitos
Write-Paso '1/8 Verificando requisitos'
$identidad = Test-CredencialesAws
$cuenta = $identidad.Account
Write-Ok "CLI de AWS con credenciales: cuenta $cuenta, identidad $($identidad.Arn)"
if ($identidad.Arn -match ':root$') { Write-Aviso 'Estás usando el usuario raíz. Se recomienda el usuario IAM sicna-deploy (ver README).' }

if (-not (Test-Comando 'docker')) { throw 'No se encontró Docker. Instala y abre Docker Desktop.' }
$r = Invoke-Externo -Programa 'docker' -Argumentos @('info', '--format', '{{.OSType}}/{{.Architecture}}')
if ($r.Codigo -ne 0) { throw 'Docker no responde: abre Docker Desktop y espera a que diga "Engine running".' }
$dockerOs = $r.Salida.Trim()
if ($dockerOs -notmatch '^linux/(x86_64|amd64)') { Write-Aviso "Docker es $dockerOs; se construirá con --platform linux/amd64 (más lento si no es amd64)." }
Write-Ok "Docker: $dockerOs"

if (-not (Test-Path (Join-Path $script:DirFront 'Dockerfile'))) { throw "No se encontró srs-front en $($script:DirFront)" }

if (-not $OmitirHis) {
    if (-not (Test-Comando 'sqlcmd')) { throw 'No se encontró sqlcmd (necesario para respaldar BDHIS_PRUEBA). Usa -OmitirHis para saltar ese paso.' }
    $r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSqlLocal, '-E', '-C', '-b', '-h', '-1', '-W', '-Q',
        "SET NOCOUNT ON; SELECT CAST(DB_ID(N'$BaseHis') AS varchar(10)) + '|' + CAST(SERVERPROPERTY('ProductMajorVersion') AS varchar(5))")
    if ($r.Codigo -ne 0) { throw "No se pudo conectar al SQL Server local '$InstanciaSqlLocal' con autenticación de Windows: $($r.Error)$($r.Salida)" }
    $partes = $r.Salida.Trim().Split('|')
    if ($partes[0] -eq 'NULL' -or $partes[0] -eq '') { throw "La instancia '$InstanciaSqlLocal' no tiene la base $BaseHis (prueba -InstanciaSqlLocal '.\GER')." }
    $versionLocal = [int]$partes[1]
    Write-Ok "SQL Server local '$InstanciaSqlLocal' tiene $BaseHis (versión mayor $versionLocal)"
}

# ------------------------------------------------------------------ 2. Plan y confirmación
Write-Paso "2/8 Recursos que se crearán en la cuenta (región $Region)"
@(
    "Pila CloudFormation '$NombrePila' con:",
    '  - VPC 10.20.0.0/16: 2 subredes públicas + 2 privadas (2 zonas), Internet Gateway, SIN NAT Gateway',
    "  - $CantidadServidores EC2 $TipoInstanciaApp ($($script:TiposInstanciaApp[$TipoInstanciaApp].Vcpu) vCPU, $($script:TiposInstanciaApp[$TipoInstanciaApp].Ram) c/u) Amazon Linux 2023, sin SSH (SSM): $(($servidores | ForEach-Object { "app-$_" }) -join ', ') (repartidas en 2 zonas: a y c en la A, b en la B)",
    "    Docker Compose en cada una: frontend, api-lb y $ReplicasBackend réplica(s) del backend ($replicasTxt; $(if ($ReplicasBackend -eq 1) { '2 procesos' } else { '1 proceso c/u' }))",
    "  - Application Load Balancer público (solo acepta a CloudFront): reparte entre las $totalReplicas réplicas de las $CantidadServidores EC2 (puertos 8001-$(8000 + $ReplicasBackend) de cada una)",
    '  - ElastiCache Redis cache.t4g.micro (privado, TLS + contraseña): caché de lectura y límites de login compartidos',
    '  - CloudFront con HTTPS https://xxxx.cloudfront.net',
    '  - RDS PostgreSQL db.t4g.micro (20 GB gp3, privada) y RDS SQL Server Express db.t3.micro (20 GB gp3, privada); el disco de ambas crece solo hasta 100 GB',
    $(if ($SinReplica) { '  - SIN réplica de lectura (-SinReplica)' } else { '  - Réplica de lectura de PostgreSQL db.t4g.micro (privada): listados y estadísticas leen de ella' }),
    '  - Bucket S3 de respaldos y evidencias de reclamos (evidencias/), 2 repositorios ECR, roles IAM, parámetros SSM'
) | ForEach-Object { Write-Info $_ }

# Pila existente: qué cambia en la EC2 (solo lectura).
$pilaActual = Invoke-Aws -Argumentos @('cloudformation', 'describe-stacks', '--stack-name', $NombrePila, '--query', 'Stacks[0].Parameters') -Json -PermitirFallo
if ($pilaActual) {
    $tipoActual = ($pilaActual | Where-Object { $_.ParameterKey -in @('TipoInstanciaApp', 'TipoInstancia') } | Select-Object -First 1).ParameterValue
    $repActual = ($pilaActual | Where-Object { $_.ParameterKey -eq 'ReplicasBackend' } | Select-Object -First 1).ParameterValue
    if (-not $repActual) { $repActual = '2' }
    $srvActual = ($pilaActual | Where-Object { $_.ParameterKey -eq 'CantidadServidores' } | Select-Object -First 1).ParameterValue
    if (-not $srvActual) { $srvActual = '1' }
    Write-Info "Pila actual: $srvActual x EC2 $tipoActual con $repActual réplicas  ->  nueva: $CantidadServidores x EC2 $TipoInstanciaApp con $ReplicasBackend réplicas"
    if ($srvActual -eq '1' -or $tipoActual -ne $TipoInstanciaApp) {
        Write-Aviso 'Las EC2 se REEMPLAZAN (de 1 a varias EC2 y/o cambia el tipo): instancias y discos nuevos.'
        Write-Aviso '  Se conservan las RDS (PostgreSQL y BDHIS_PRUEBA), SSM, ECR, S3, ALB y CloudFront (misma URL).'
        Write-Aviso '  Las evidencias que estaban en el disco de la EC2 anterior NO se migran a S3.'
        Write-Aviso '  La API no responde desde que CloudFormation cambia los destinos del ALB hasta que termina el paso 7 (~10-15 min).'
    } elseif ([string]$repActual -ne [string]$ReplicasBackend -or [string]$srvActual -ne [string]$CantidadServidores) {
        Write-Info 'Mismas EC2: cambian los destinos del ALB, el grupo de seguridad y los parámetros SSM (se agrega o quita app-c).'
    }
}
$costos = Get-EstimacionCostos -TipoInstancia $TipoInstanciaApp -CantidadServidores $CantidadServidores -ReplicaLectura (-not $SinReplica)
Write-Host ''
$costos | Format-Table @{ Label = 'Recurso'; Expression = { $_.Recurso } }, @{ Label = 'USD/mes (aprox.)'; Expression = { '{0,8:N2}' -f $_.UsdMes }; Align = 'Right' } -AutoSize | Out-String | Write-Host
$total = ($costos | Measure-Object -Property UsdMes -Sum).Sum
Write-Host ("  Total estimado: ~US$ {0:N0} al mes encendido 24/7 (~US$ {1:N2} por día)." -f $total, ($total / 30)) -ForegroundColor Yellow
Write-Info 'Se descuenta de los créditos del plan gratuito. Apagado (apagar.ps1) sigue costando ~US$ 1,5 por día (ALB, IPv4, discos y Redis, que no se puede detener).'
if (-not $SinReplica) { Write-Info 'Con réplica de lectura, AWS no deja detener PostgreSQL: apagado cuesta ~US$ 2,4 por día.' }
Write-Info 'Precios on-demand aproximados; verifica en https://calculator.aws/ y configura un presupuesto (ver README).'
if ($SoloPlan) { Write-Ok 'Solo plan: no se creó ni cambió nada.'; return }
if (-not $Confirmado) { Write-Aviso 'Falta -Confirmado: no se creó nada. Revisa el plan (-SoloPlan) y vuelve a ejecutar con -Confirmado.'; exit 2 }

# ------------------------------------------------------------------ 3. Secretos en SSM
Write-Paso '3/8 Secretos en SSM Parameter Store (SecureString; los existentes no se cambian)'
Set-ParametroSeguro -Relativo $script:Ssm.JwtSecret -Valor (New-TextoAleatorio 48) -SoloSiNoExiste -Descripcion 'SICNA JWT_SECRET'
Set-ParametroSeguro -Relativo $script:Ssm.AuditChainKey -Valor (New-TextoAleatorio 48) -SoloSiNoExiste -Descripcion 'SICNA AUDIT_CHAIN_KEY (no rotar)'
Set-ParametroSeguro -Relativo $script:Ssm.MfaKey -Valor (New-ClaveMfa) -SoloSiNoExiste -Descripcion 'SICNA MFA_ENCRYPTION_KEY'
Set-ParametroSeguro -Relativo $script:Ssm.DbAdminPassword -Valor (New-ClaveAlfanumerica 32) -SoloSiNoExiste -Descripcion 'SICNA PostgreSQL maestro (sicna_owner)'
Set-ParametroSeguro -Relativo $script:Ssm.DbAppPassword -Valor (New-ClaveAlfanumerica 32) -SoloSiNoExiste -Descripcion 'SICNA PostgreSQL sicna_app'
Set-ParametroSeguro -Relativo $script:Ssm.MssqlAdminPass -Valor (New-ClaveAlfanumerica 32) -SoloSiNoExiste -Descripcion 'SICNA SQL Server maestro (solo restaurar/crear login)'
Set-ParametroSeguro -Relativo $script:Ssm.MssqlAppPass -Valor (New-ClaveAlfanumerica 32) -SoloSiNoExiste -Descripcion 'SICNA SQL Server sicna_his_ro (solo lectura)'
Set-ParametroSeguro -Relativo $script:Ssm.OrigenSecreto -Valor (New-TextoAleatorio 32) -SoloSiNoExiste -Descripcion 'SICNA cabecera X-Origin-Verify CloudFront->ALB'
# AUTH de ElastiCache: 16-128 caracteres imprimibles sin @ " / (alfanumérica: también va sin escapar en REDIS_URL).
Set-ParametroSeguro -Relativo $script:Ssm.RedisToken -Valor (New-ClaveAlfanumerica 48) -SoloSiNoExiste -Descripcion 'SICNA contraseña AUTH de ElastiCache Redis'
Write-Ok 'Secretos listos (no se muestran)'

# ------------------------------------------------------------------ 4. Versiones y datos de la región
Write-Paso '4/8 Consultando versiones de motores y la lista de prefijos de CloudFront'
$prefijos = Invoke-Aws -Argumentos @('ec2', 'describe-managed-prefix-lists', '--filters', 'Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing',
    '--query', 'PrefixLists[0].PrefixListId') -Texto
if ($prefijos -notmatch '^pl-') { throw 'No se encontró la lista de prefijos administrada de CloudFront' }
Write-Ok "Lista de prefijos CloudFront: $prefijos"

$mayorSql = '17.00'
if (-not $OmitirHis -and $versionLocal -lt 17) { $mayorSql = ('{0}.00' -f $versionLocal) }
$versionesSql = Invoke-Aws -Argumentos @('rds', 'describe-db-engine-versions', '--engine', 'sqlserver-ex',
    '--query', "DBEngineVersions[?starts_with(EngineVersion, '$mayorSql')].EngineVersion") -Json
if (-not $versionesSql) { throw "RDS no ofrece sqlserver-ex $mayorSql en $Region. Un .bak de SQL Server $mayorSql no se puede restaurar en una versión menor." }
$versionSql = @($versionesSql)[-1]
$opcSql = Invoke-Aws -Argumentos @('rds', 'describe-orderable-db-instance-options', '--engine', 'sqlserver-ex', '--engine-version', $versionSql,
    '--db-instance-class', 'db.t3.micro', '--query', 'OrderableDBInstanceOptions[0]') -Json
if ($null -eq $opcSql) { throw "db.t3.micro no está disponible para sqlserver-ex $versionSql; edita ClaseRdsSqlServer (db.t3.small)." }
$cifrarSql = if ($opcSql.SupportsStorageEncryption) { 'true' } else { 'false' }
Write-Ok "SQL Server Express: $versionSql (cifrado en reposo: $cifrarSql)"

$versionesPg = Invoke-Aws -Argumentos @('rds', 'describe-db-engine-versions', '--engine', 'postgres',
    '--query', "DBEngineVersions[?starts_with(EngineVersion, '18.')].EngineVersion") -Json
if (-not $versionesPg) { throw 'RDS no ofrece PostgreSQL 18 en la región' }
$versionPg = @($versionesPg)[-1]
Write-Ok "PostgreSQL: $versionPg"

# ------------------------------------------------------------------ 5. Imágenes
$registro = "$cuenta.dkr.ecr.$Region.amazonaws.com"
$repoBack = "$registro/$NombrePila-back"
$repoFront = "$registro/$NombrePila-front"
if ($OmitirImagenes -and (Test-ParametroSsm 'config/imagen-backend')) {
    $imagenBack = Get-ParametroSsm 'config/imagen-backend'
    $imagenFront = Get-ParametroSsm 'config/imagen-frontend'
    Write-Paso "5/8 Se reutilizan las imágenes actuales ($imagenBack)"
} else {
    $tag = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
    $imagenBack = "${repoBack}:$tag"
    $imagenFront = "${repoFront}:$tag"
    Write-Paso "5/8 Construyendo imágenes linux/amd64 (tag $tag)"
    Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenBack, $script:DirBack)
    Invoke-Docker @('build', '--platform', 'linux/amd64', '-t', $imagenFront, $script:DirFront)
    Write-Ok 'Imágenes construidas'
}

# ------------------------------------------------------------------ 6. Pila de CloudFormation
Write-Paso "6/8 Pila CloudFormation '$NombrePila' (puede tardar 20-40 min la primera vez: RDS y CloudFront)"
$secretoOrigen = Get-ParametroSsm $script:Ssm.OrigenSecreto -Descifrar
$parametros = @(
    @{ ParameterKey = 'NombreProyecto'; ParameterValue = $NombrePila },
    @{ ParameterKey = 'PrefijoSsm'; ParameterValue = $script:PrefijoSsm },
    @{ ParameterKey = 'ImagenBackend'; ParameterValue = $imagenBack },
    @{ ParameterKey = 'ImagenFrontend'; ParameterValue = $imagenFront },
    @{ ParameterKey = 'CantidadServidores'; ParameterValue = [string]$CantidadServidores },
    @{ ParameterKey = 'TipoInstanciaApp'; ParameterValue = $TipoInstanciaApp },
    @{ ParameterKey = 'ReplicasBackend'; ParameterValue = [string]$ReplicasBackend },
    @{ ParameterKey = 'ReplicaLectura'; ParameterValue = $(if ($SinReplica) { 'false' } else { 'true' }) },
    @{ ParameterKey = 'VersionPostgres'; ParameterValue = $versionPg },
    @{ ParameterKey = 'VersionSqlServer'; ParameterValue = $versionSql },
    @{ ParameterKey = 'VersionMayorSqlServer'; ParameterValue = $mayorSql },
    @{ ParameterKey = 'CifrarSqlServer'; ParameterValue = $cifrarSql },
    @{ ParameterKey = 'ListaPrefijosCloudFront'; ParameterValue = $prefijos },
    @{ ParameterKey = 'SecretoOrigen'; ParameterValue = $secretoOrigen }
)
$secretoOrigen = $null
$archivoParams = New-ArchivoTemporal '.json'
$plantillaUri = 'file://' + $script:Plantilla.Replace('\', '/')
try {
    Write-ArchivoSinBom $archivoParams (ConvertTo-Json $parametros -Depth 3)
    $paramsUri = 'file://' + $archivoParams.Replace('\', '/')
    $existente = Get-SalidasPila
    if ($null -eq $existente) {
        [void](Invoke-Aws -Argumentos @('cloudformation', 'create-stack', '--stack-name', $NombrePila, '--template-body', $plantillaUri,
                '--parameters', $paramsUri, '--capabilities', 'CAPABILITY_IAM', '--on-failure', 'DELETE',
                '--tags', "Key=Proyecto,Value=$NombrePila") -Texto)
        $espera = 'stack-create-complete'
    } else {
        if ($existente._Estado -match '_IN_PROGRESS$') { throw "La pila está en estado $($existente._Estado); espera a que termine." }
        # Antes de actualizar: si una EC2 se reemplaza o se crea, su user-data arranca con estos archivos (compose de N
        # réplicas y sicna.sh nuevos) y no con los de la versión anterior. Se vuelven a subir en el paso 6.
        if ($existente.BucketRespaldos) {
            [void](Invoke-Aws -Argumentos @('s3', 'sync', (Join-Path $script:DirAws 'compose'), "s3://$($existente.BucketRespaldos)/deploy/", '--delete',
                    '--exclude', '*.pyc', '--exclude', '__pycache__/*', '--only-show-errors') -Texto)
            Write-Info 'Archivos de despliegue actualizados en S3 antes de actualizar la pila'
        }
        $r = Invoke-Aws -Argumentos @('cloudformation', 'update-stack', '--stack-name', $NombrePila, '--template-body', $plantillaUri,
            '--parameters', $paramsUri, '--capabilities', 'CAPABILITY_IAM', '--tags', "Key=Proyecto,Value=$NombrePila") -Texto -PermitirFallo
        if ($null -eq $r -and $script:UltimoErrorAws -match 'No updates are to be performed') { $espera = $null; Write-Ok 'La pila ya estaba al día' }
        elseif ($null -eq $r) { throw "No se pudo actualizar la pila: $script:UltimoErrorAws" }
        else { $espera = 'stack-update-complete' }
    }
} finally { Remove-ArchivoSeguro $archivoParams }

if ($espera) {
    Write-Info 'Esperando a CloudFormation (se consulta cada 30 s)...'
    $ok = Invoke-Aws -Argumentos @('cloudformation', 'wait', $espera, '--stack-name', $NombrePila) -Texto -PermitirFallo
    if ($null -eq $ok) {
        Write-Aviso 'La pila no terminó bien. Últimos eventos con error:'
        $ev = Invoke-Aws -Argumentos @('cloudformation', 'describe-stack-events', '--stack-name', $NombrePila, '--max-items', '40') -Json -PermitirFallo
        if ($ev) { $ev.StackEvents | Where-Object { $_.ResourceStatus -match 'FAILED' } | Select-Object -First 8 | ForEach-Object { Write-Aviso "$($_.LogicalResourceId): $($_.ResourceStatusReason)" } }
        throw 'Falló la creación/actualización de la pila (ver eventos arriba y en la consola de CloudFormation).'
    }
}
$salidas = Get-SalidasPila
Write-Ok "Pila en estado $($salidas._Estado)"

if (-not $OmitirImagenes) {
    Write-Info 'Subiendo imágenes a ECR...'
    # PowerShell 5.1 altera lo que se envía por tubería a un programa nativo (salto de línea/codificación)
    # y ECR responde 400. Se pasa la clave desde un archivo temporal con la redirección de cmd (bytes exactos).
    $claveEcr = (Invoke-Aws -Argumentos @('ecr', 'get-login-password') -Texto).Trim()
    $archivoClave = Join-Path $env:TEMP ('sicna-ecr-' + [guid]::NewGuid().ToString('N') + '.txt')
    try {
        [IO.File]::WriteAllText($archivoClave, $claveEcr, (New-Object System.Text.UTF8Encoding $false))
        $claveEcr = $null
        $ErrorActionPreference = 'Continue'
        & cmd.exe /c "docker login --username AWS --password-stdin $registro < `"$archivoClave`"" 2>&1 | Out-Null
        $codigoLogin = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
    } finally {
        if (Test-Path $archivoClave) { Remove-Item $archivoClave -Force }
    }
    if ($codigoLogin -ne 0) { throw 'docker login en ECR falló' }
    Invoke-Docker @('push', '--quiet', $imagenBack)
    Invoke-Docker @('push', '--quiet', $imagenFront)
    [void](Invoke-Externo -Programa 'docker' -Argumentos @('logout', $registro))
    Write-Ok 'Imágenes en ECR'
}

Write-Info 'Subiendo archivos de despliegue (compose, Caddyfile, scripts) a S3...'
[void](Invoke-Aws -Argumentos @('s3', 'sync', (Join-Path $script:DirAws 'compose'), "s3://$($salidas.BucketRespaldos)/deploy/", '--delete',
        '--exclude', '*.pyc', '--exclude', '__pycache__/*', '--only-show-errors') -Texto)
Write-Ok "Archivos en s3://$($salidas.BucketRespaldos)/deploy/"

# ------------------------------------------------------------------ 7. EC2: migraciones, arranque y seed
# app-a (IdInstancia) migra y siembra UNA vez; luego todas arrancan (el esquema ya está listo para todas).
$idInstancia = $salidas.IdInstancia
$idsInstancias = Get-IdsInstancias $salidas
Write-Paso "7/8 Preparando las $($idsInstancias.Count) EC2 por SSM (sin SSH): $($idsInstancias -join ', ')"
foreach ($id in $idsInstancias) { Wait-SsmEnLinea $id; Write-Ok "$id en línea en SSM" }
foreach ($id in $idsInstancias) { Invoke-SicnaEc2 -IdInstancia $id -Accion 'preparar' -TimeoutSeg 1200 }
Invoke-SicnaEc2 -IdInstancia $idInstancia -Accion 'migrar' -TimeoutSeg 900
foreach ($id in $idsInstancias) { Invoke-SicnaEc2 -IdInstancia $id -Accion 'arrancar' -TimeoutSeg 900 }
Invoke-SicnaEc2 -IdInstancia $idInstancia -Accion 'sembrar' -TimeoutSeg 600
Write-Ok "Migraciones y seed --no-demo (en app-a) y contenedores en las $($idsInstancias.Count) EC2 listos"

# ------------------------------------------------------------------ 7b. BDHIS_PRUEBA
if (-not $OmitirHis) {
    Write-Paso "7b/8 $BaseHis -> RDS SQL Server (respaldo local, S3, restauración nativa, login de solo lectura)"
    $bucket = $salidas.BucketRespaldos
    $claveS3 = "his/$BaseHis.bak"
    $yaSubido = Invoke-Aws -Argumentos @('s3api', 'head-object', '--bucket', $bucket, '--key', $claveS3) -Json -PermitirFallo
    if ($null -eq $yaSubido -or $RehacerRespaldoHis) {
        $servicio = if ($InstanciaSqlLocal -match '\\(.+)$') { 'MSSQL$' + $Matches[1] } else { 'MSSQLSERVER' }
        $cuentaServicio = (Get-CimInstance Win32_Service -Filter "Name='$servicio'").StartName
        if (-not $cuentaServicio) { throw "No se encontró el servicio $servicio" }
        $dirBak = Join-Path ([System.IO.Path]::GetTempPath()) ('sicna-bak-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
        New-Item -ItemType Directory -Path $dirBak | Out-Null
        try {
            # La cuenta del servicio de SQL Server escribe el .bak en esta carpeta temporal.
            $r = Invoke-Externo -Programa 'icacls' -Argumentos @($dirBak, '/grant', "${cuentaServicio}:(OI)(CI)M")
            if ($r.Codigo -ne 0) { throw "No se pudo dar permiso a $cuentaServicio sobre ${dirBak}: $($r.Salida)" }
            $bak = Join-Path $dirBak "$BaseHis.bak"
            Write-Info "Respaldando $BaseHis (COPY_ONLY, comprimido)..."
            $r = Invoke-Externo -Programa 'sqlcmd' -Argumentos @('-S', $InstanciaSqlLocal, '-E', '-C', '-b', '-Q',
                "BACKUP DATABASE [$BaseHis] TO DISK = N'$bak' WITH COPY_ONLY, INIT, FORMAT, COMPRESSION, CHECKSUM, STATS = 50")
            if ($r.Codigo -ne 0) { throw "BACKUP falló: $($r.Salida) $($r.Error)" }
            $mb = [Math]::Round((Get-Item -LiteralPath $bak).Length / 1MB, 1)
            Write-Ok "Respaldo de $mb MB"
            if ($mb -gt 10240) { throw 'SQL Server Express en RDS solo restaura respaldos de hasta 10 GB' }
            [void](Invoke-Aws -Argumentos @('s3', 'cp', $bak, "s3://$bucket/$claveS3", '--only-show-errors') -Texto)
            Write-Ok "Subido a s3://$bucket/$claveS3"
        } finally { Remove-Item -LiteralPath $dirBak -Recurse -Force -ErrorAction SilentlyContinue }
    } else {
        Write-Ok "Ya existe s3://$bucket/$claveS3 (usa -RehacerRespaldoHis para regenerarlo)"
    }
    Invoke-SicnaEc2 -IdInstancia $idInstancia -Accion 'his-restaurar' -Argumentos @("arn:aws:s3:::$bucket/$claveS3") -TimeoutSeg 3600
    Invoke-SicnaEc2 -IdInstancia $idInstancia -Accion 'his-login' -TimeoutSeg 600
    Write-Ok "$BaseHis restaurada; la app la lee con sicna_his_ro (solo db_datareader)"
}

# ------------------------------------------------------------------ 8. Prueba de humo
Write-Paso "8/8 Prueba de humo contra $($salidas.UrlPublica)"
$url = $salidas.UrlPublica.TrimEnd('/')
# Los destinos nuevos (8003..800N) necesitan 2 health checks seguidos (~30 s) para recibir tráfico.
$limiteSanos = (Get-Date).AddMinutes(4)
do {
    $salud = Invoke-Aws -Argumentos @('elbv2', 'describe-target-health', '--target-group-arn', $salidas.GrupoDestinosApi,
        '--query', 'TargetHealthDescriptions[].{P:Target.Port,E:TargetHealth.State}') -Json -PermitirFallo
    $sanos = @($salud | Where-Object { $_.E -eq 'healthy' }).Count
    if ($sanos -ge $totalReplicas) { break }
    Start-Sleep -Seconds 10
} while ((Get-Date) -lt $limiteSanos)
Write-Info "Destinos sanos en el grupo api del ALB: $sanos de $totalReplicas ($((@($salud) | Sort-Object P | ForEach-Object { "$($_.P)=$($_.E)" }) -join ', '))"
$instancias = @{}
$fallos = 0
# Round robin del ALB entre todos los destinos: con 4 peticiones por réplica cada una debería aparecer al menos una vez.
$intentos = [Math]::Max(10, 4 * $totalReplicas)
for ($i = 1; $i -le $intentos; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "$url/api" -UseBasicParsing -TimeoutSec 20 -Headers @{ 'Cache-Control' = 'no-cache' }
        if ($resp.StatusCode -ne 200) { $fallos++ }
        $inst = $resp.Headers['X-Instance']
        if ($inst) { $instancias[$inst] = 1 + [int]$instancias[$inst] }
    } catch { $fallos++; Write-Aviso "GET /api falló: $($_.Exception.Message)" }
}
if ($fallos -eq 0) { Write-Ok "GET /api -> 200 en $intentos de $intentos peticiones" } else { Write-Aviso "GET /api falló $fallos de $intentos veces" }
$esperadas = foreach ($srv in $servidores) { 1..$ReplicasBackend | ForEach-Object { "$srv-backend-$_" } }
$faltantes = @($esperadas | Where-Object { -not $instancias.ContainsKey($_) })
$reparto = ($instancias.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', '
if ($faltantes.Count -eq 0) { Write-Ok "Balanceo entre las $totalReplicas réplicas de las $CantidadServidores EC2: $reparto" }
else { Write-Aviso "X-Instance vista: $reparto; faltan $($faltantes -join ', ') (¿destino aún 'initial'/'unhealthy' en el ALB? ver estado.ps1)" }
try {
    $login = Invoke-WebRequest -Uri "$url/login" -UseBasicParsing -TimeoutSec 30
    Write-Ok "GET /login -> $($login.StatusCode)"
} catch { Write-Aviso "GET /login falló: $($_.Exception.Message)" }
try {
    [void](Invoke-WebRequest -Uri "http://$($salidas.DnsAlb)/api" -UseBasicParsing -TimeoutSec 10)
    Write-Aviso 'El ALB respondió sin pasar por CloudFront (revisar SG/cabecera secreta)'
} catch { Write-Ok 'Acceso directo al ALB bloqueado (solo CloudFront)' }

$minutos = [Math]::Round(((Get-Date) - $inicio).TotalMinutes, 0)
Write-Host ''
Write-Host "SICNA desplegado en $minutos min:  $url" -ForegroundColor Green
Write-Host ''
Write-Host 'Contraseñas iniciales (aleatorias, generadas por el seed; cámbialas al ingresar):'
foreach ($u in @('admin', 'coordinador', 'usuario')) {
    Write-Host "  aws ssm get-parameter --name $(Get-NombreSsm "usuarios/$u") --with-decryption --query Parameter.Value --output text --region $Region"
}
Write-Host 'admin y coordinador deben configurar MFA (app autenticadora) en el primer ingreso.'
Write-Host 'Estado y costo: .\estado.ps1   Apagar: .\apagar.ps1   Encender: .\encender.ps1   Borrar todo: .\borrar.ps1'
