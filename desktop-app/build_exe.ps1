# Compila Mixcoara Desktop en desktop-app\dist\Mixcoara\Mixcoara.exe
$ErrorActionPreference = "Stop"

$DesktopDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $DesktopDir
$VenvPython = Join-Path $DesktopDir ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creando entorno virtual en desktop-app\.venv..."
    python -m venv (Join-Path $DesktopDir ".venv")
    & $VenvPython -m pip install -r (Join-Path $RepoRoot "requisitos.txt")
}

Write-Host "Generando mixcoara.ico..."
& $VenvPython -c "import sys; sys.path.insert(0, r'$DesktopDir'); from src import paths, win_helpers; win_helpers.ensure_ico(paths.icon_image_path(), paths.icon_ico_path())"

Write-Host "Empaquetando Mixcoara.exe con PyInstaller..."
Push-Location $DesktopDir
try {
    & $VenvPython -m PyInstaller --noconfirm --clean Mixcoara.spec
} finally {
    Pop-Location
}

$ExePath = Join-Path $DesktopDir "dist\Mixcoara\Mixcoara.exe"
Write-Host ""
Write-Host "Listo: $ExePath"
