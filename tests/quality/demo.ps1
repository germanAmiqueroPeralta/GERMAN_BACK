# Demostraciones en vivo de los escenarios de calidad de SICNA.
#
# Uso (desde srs-back, con el backend corriendo):
#   powershell -ExecutionPolicy Bypass -File tests\quality\demo.ps1 <escenario>
#
# Escenarios:
#   arquitectura  Prueba de arquitectura: las capas y el acceso entre modulos (ADR-001, 002, 003)
#   seguridad     Postman/Newman: padre y coordinador (S1, S2), integridad (S5) y auditoria (S6)
#   his-caido     Levanta un backend con HIS-MINSA caido (puerto 8011) y comprueba que SICNA sigue (S4)
#   carga         k6: carga progresiva rapida (~1 min, hasta 200 usuarios) (S3)
#   cobertura     pytest con reporte de cobertura y lo abre en el navegador
#   todo          arquitectura + seguridad + his-caido
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("arquitectura", "seguridad", "his-caido", "carga", "cobertura", "todo")]
    [string]$Escenario,
    [string]$BaseUrl = "http://127.0.0.1:8004",
    [int]$Usuarios = 200
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }
$coleccion = "tests\quality\postman\SICNA-escenarios-calidad.postman_collection.json"
$entorno = "tests\quality\postman\SICNA-local.postman_environment.json"

function Titulo($texto) {
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor DarkCyan
    Write-Host "  $texto" -ForegroundColor Cyan
    Write-Host ("=" * 70) -ForegroundColor DarkCyan
}

function Exigir-Backend($url) {
    try { Invoke-WebRequest "$url/api" -UseBasicParsing -TimeoutSec 3 | Out-Null }
    catch { throw "El backend no responde en $url. Levantalo primero: .venv\Scripts\python -m uvicorn main:app --port 8004" }
}

function Demo-Arquitectura {
    Titulo "ADR-001/002/003 - Las capas y el acceso entre modulos se respetan"
    & $python -m pytest tests/quality -q -p no:cacheprovider
}

function Demo-Seguridad {
    Titulo "S1, S2, S5, S6 - Seguridad, integridad y trazabilidad (Postman/Newman)"
    Exigir-Backend $BaseUrl
    npx --yes newman@6 run $coleccion -e $entorno --env-var "base_url=$BaseUrl" `
        --folder "00 Preparacion (datos de referencia)" `
        --folder "S1 Seguridad - el padre solo accede a sus hijos" `
        --folder "S2 Seguridad - el coordinador no administra la plataforma" `
        --folder "S5 Integridad - controles CRED validos y sin duplicados" `
        --folder "S6 Trazabilidad - todo cambio queda auditado"
}

function Demo-HisCaido {
    Titulo "S4 - Disponibilidad: HIS-MINSA no responde"
    $puerto = 8011
    Write-Host "Levantando un backend con HIS-MINSA apuntando a una IP sin servidor (puerto $puerto)..." -ForegroundColor Yellow
    $env:MSSQL_HOST = "10.255.255.1"
    $proc = Start-Process -FilePath $python -ArgumentList "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "$puerto" `
        -WorkingDirectory $root -PassThru -WindowStyle Hidden
    Remove-Item Env:\MSSQL_HOST
    try {
        $listo = $false
        for ($i = 0; $i -lt 40 -and -not $listo; $i++) {
            Start-Sleep -Seconds 1
            try { Invoke-WebRequest "http://127.0.0.1:$puerto/api" -UseBasicParsing -TimeoutSec 2 | Out-Null; $listo = $true } catch {}
        }
        if (-not $listo) { throw "El backend de prueba no arranco en el puerto $puerto (puede estar ocupado)" }
        npx --yes newman@6 run $coleccion -e $entorno --env-var "base_url=http://127.0.0.1:$puerto" `
            --folder "S4 Disponibilidad - HIS-MINSA no responde"
    }
    finally {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        Write-Host "Backend de prueba detenido." -ForegroundColor Yellow
    }
}

function Demo-Carga {
    Titulo "S3 - Rendimiento: carga progresiva con k6 (demo rapida, hasta $Usuarios usuarios)"
    Exigir-Backend $BaseUrl
    $k6 = (Get-Command k6 -ErrorAction SilentlyContinue).Source
    if (-not $k6) { $k6 = "C:\Program Files\k6\k6.exe" }
    $salida = Join-Path $env:TEMP "sicna-k6-demo"
    New-Item -ItemType Directory -Force $salida | Out-Null
    & $k6 run -e RAPIDO=1 -e "MAX_VUS=$Usuarios" -e "BASE_URL=$BaseUrl" -e "RESULTS_DIR=$salida" tests/quality/k6/carga-2000-usuarios.js
    Write-Host ""
    Write-Host "Resultados de la prueba completa (2 000 usuarios): tests\quality\RESULTADOS.md" -ForegroundColor Yellow
}

function Demo-Cobertura {
    Titulo "Pruebas automatizadas con reporte de cobertura"
    & $python -m pytest -q -p no:cacheprovider --cov --cov-report=term --cov-report=html
    Start-Process (Join-Path $root "coverage\html\index.html")
}

switch ($Escenario) {
    "arquitectura" { Demo-Arquitectura }
    "seguridad" { Demo-Seguridad }
    "his-caido" { Demo-HisCaido }
    "carga" { Demo-Carga }
    "cobertura" { Demo-Cobertura }
    "todo" { Demo-Arquitectura; Demo-Seguridad; Demo-HisCaido }
}
