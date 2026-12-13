<#
.SYNOPSIS
  Borra TODO SICNA de AWS: pila (VPC, EC2, ALB, CloudFront, Redis, RDS y réplica SIN snapshot final, IAM), bucket
  (respaldos y evidencias), imágenes de ECR y parámetros /sicna/* de SSM. Irreversible: pide escribir el
  nombre de la pila, o pasarlo en -ConfirmarNombre (sin pregunta interactiva, p. ej. desde otra herramienta).
.EXAMPLE
  .\borrar.ps1
  .\borrar.ps1 -ConfirmarNombre sicna
#>
[CmdletBinding()]
param([string]$NombrePila = 'sicna', [string]$Region = 'us-east-2', [switch]$ConservarParametros, [string]$ConfirmarNombre)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'comunes.ps1')
Set-Contexto -NombrePila $NombrePila -Region $Region
$id = Test-CredencialesAws

Write-Paso "Se borrará en la cuenta $($id.Account) ($Region):"
Write-Info "- Pila '$NombrePila' y todos sus recursos. Las bases de datos RDS se borran SIN snapshot (se pierden los datos)."
Write-Info "- Bucket $NombrePila-respaldos-$($id.Account) (respaldo .bak, archivos de despliegue y evidencias de reclamos)"
Write-Info "- Imágenes de ECR $NombrePila-back y $NombrePila-front"
if (-not $ConservarParametros) { Write-Info "- Parámetros de SSM bajo $($script:PrefijoSsm)/ (secretos y contraseñas iniciales)" }
$respuesta = if ($ConfirmarNombre) { $ConfirmarNombre } else { Read-Host "Escribe el nombre de la pila ($NombrePila) para confirmar" }
if ($respuesta -ne $NombrePila) { Write-Aviso 'Cancelado: no se borró nada.'; return }

$s = Get-SalidasPila
if ($null -ne $s) {
    if ($s.ContainsKey('BucketRespaldos')) {
        Write-Paso "Vaciando s3://$($s.BucketRespaldos)"
        [void](Invoke-Aws -Argumentos @('s3', 'rm', "s3://$($s.BucketRespaldos)", '--recursive', '--only-show-errors') -Texto -PermitirFallo)
        Write-Ok 'Bucket vacío'
    }
    Write-Paso 'Borrando imágenes de ECR'
    foreach ($repo in @("$NombrePila-back", "$NombrePila-front")) {
        $imgs = Invoke-Aws -Argumentos @('ecr', 'list-images', '--repository-name', $repo, '--query', 'imageIds[].imageDigest') -Json -PermitirFallo
        $digests = @($imgs | Where-Object { $_ })
        for ($i = 0; $i -lt $digests.Count; $i += 100) {
            $lote = $digests[$i..([Math]::Min($i + 99, $digests.Count - 1))] | ForEach-Object { "imageDigest=$_" }
            [void](Invoke-Aws -Argumentos (@('ecr', 'batch-delete-image', '--repository-name', $repo, '--image-ids') + $lote) -Texto -PermitirFallo)
        }
        Write-Ok "${repo}: $($digests.Count) imágenes borradas"
    }
    Write-Paso "Borrando la pila '$NombrePila' (10-20 min: RDS, Redis y CloudFront tardan)"
    [void](Invoke-Aws -Argumentos @('cloudformation', 'delete-stack', '--stack-name', $NombrePila) -Texto)
    $ok = Invoke-Aws -Argumentos @('cloudformation', 'wait', 'stack-delete-complete', '--stack-name', $NombrePila) -Texto -PermitirFallo
    if ($null -eq $ok) { throw "La pila no se pudo borrar por completo: revisa los eventos en la consola de CloudFormation. $script:UltimoErrorAws" }
    Write-Ok 'Pila borrada'
} else {
    Write-Aviso "La pila '$NombrePila' no existe; se continúa con los parámetros."
}

if (-not $ConservarParametros) {
    Write-Paso "Borrando parámetros $($script:PrefijoSsm)/*"
    # PowerShell 5.1: ConvertFrom-Json devuelve el arreglo como UN objeto; se enumera desde una variable.
    $lista = Invoke-Aws -Argumentos @('ssm', 'get-parameters-by-path', '--path', $script:PrefijoSsm, '--recursive', '--query', 'Parameters[].Name') -Json -PermitirFallo
    $nombres = @($lista | ForEach-Object { $_ } | Where-Object { $_ })
    for ($i = 0; $i -lt $nombres.Count; $i += 10) {
        $lote = $nombres[$i..([Math]::Min($i + 9, $nombres.Count - 1))]
        [void](Invoke-Aws -Argumentos (@('ssm', 'delete-parameters', '--names') + $lote) -Texto)
    }
    Write-Ok "$($nombres.Count) parámetros borrados"
}
Write-Host ''
Write-Ok 'SICNA eliminado de AWS. Revisa en Billing que no queden cargos nuevos en 24-48 h.'
