# Compila Mixcoara Desktop (PyInstaller --onedir) y opcionalmente el instalador Inno Setup 6.
# Uso:
#   powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1
#   powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1 -SkipInstaller
#   powershell -ExecutionPolicy Bypass -File desktop-app\build_exe.ps1 -CertPath cert.pfx -CertPass secreto
param(
    [string]$PythonExe = "python",
    [switch]$SkipInstaller,
    [switch]$KeepUnpacked,
    [string]$Iscc = "",
    [string]$CertPath = "",
    [string]$CertPass = "",
    [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"

$DesktopDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $DesktopDir
$CorePyDir = Join-Path $RepoRoot "android-app\app\src\main\python"

function Find-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $kitsRoot = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    if (Test-Path $kitsRoot) {
        $found = Get-ChildItem -Path $kitsRoot -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

function Invoke-CodeSign {
    param([string]$TargetPath)
    if (-not $CertPath) { return }
    if (-not (Test-Path $CertPath)) {
        throw "No se encontró el certificado de firma: $CertPath"
    }
    $signtool = Find-SignTool
    if (-not $signtool) {
        throw "No se encontró signtool.exe (instala Windows SDK o agrégalo al PATH)."
    }
    Write-Host "Firmando $TargetPath..."
    $signArgs = @("sign", "/fd", "SHA256", "/f", $CertPath)
    if ($CertPass) {
        $signArgs += @("/p", $CertPass)
    }
    if ($TimestampUrl) {
        $signArgs += @("/tr", $TimestampUrl, "/td", "SHA256")
    }
    $signArgs += $TargetPath
    & $signtool @signArgs
    if ($LASTEXITCODE -ne 0) {
        throw "signtool.exe falló al firmar $TargetPath (código $LASTEXITCODE)."
    }
}

function Find-Iscc {
    if ($Iscc) {
        if (Test-Path $Iscc) { return $Iscc }
        throw "No se encontró ISCC.exe en la ruta indicada: $Iscc"
    }
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

Write-Host "Leyendo versión desde mixcoara_info.py..."
$AppVersion = (& $PythonExe -c "import sys; sys.path.insert(0, r'$CorePyDir'); import mixcoara_info; print(mixcoara_info.VERSION)").Trim()
if (-not $AppVersion) {
    throw "No se pudo leer mixcoara_info.VERSION."
}
Write-Host "Versión detectada: $AppVersion"

$VersionInfoPath = Join-Path $DesktopDir "version_info.txt"
$parts = @($AppVersion.Split('.') | ForEach-Object { [int]($_ -replace '[^0-9]', '') })
while ($parts.Count -lt 4) { $parts += 0 }
$verTuple = "$($parts[0]), $($parts[1]), $($parts[2]), $($parts[3])"

$versionContent = @"
# UTF-8
# Información de versión de Mixcoara.exe (generada desde mixcoara_info.VERSION)
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($verTuple),
    prodvers=($verTuple),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '0C0A04B0',
          [
            StringStruct('CompanyName', 'Mixcoara'),
            StringStruct('FileDescription', 'Mixcoara - Bóveda cifrada local y WebDAV'),
            StringStruct('FileVersion', '$AppVersion'),
            StringStruct('InternalName', 'Mixcoara'),
            StringStruct('LegalCopyright', 'Mixcoara'),
            StringStruct('OriginalFilename', 'Mixcoara.exe'),
            StringStruct('ProductName', 'Mixcoara'),
            StringStruct('ProductVersion', '$AppVersion')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [3082, 1200])])
  ]
)
"@
[System.IO.File]::WriteAllText($VersionInfoPath, $versionContent, [System.Text.UTF8Encoding]::new($false))

Write-Host "Generando mixcoara.ico..."
& $PythonExe -c "import sys; sys.path.insert(0, r'$DesktopDir'); from src import paths, win_helpers; win_helpers.ensure_ico(paths.icon_image_path(), paths.icon_ico_path())"
if ($LASTEXITCODE -ne 0) { throw "Error generando mixcoara.ico." }

Write-Host "Empaquetando Mixcoara.exe con PyInstaller..."
Push-Location $DesktopDir
try {
    & $PythonExe -m PyInstaller --noconfirm --clean Mixcoara.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller falló (código $LASTEXITCODE)." }
} finally {
    Pop-Location
}

$BuildTempDir = Join-Path $DesktopDir "build\Mixcoara"
if (Test-Path $BuildTempDir) {
    Write-Host "Limpiando archivos temporales de compilación ($BuildTempDir)..."
    Remove-Item -Path $BuildTempDir -Recurse -Force -ErrorAction SilentlyContinue
}
$BuildRootDir = Join-Path $DesktopDir "build"
if ((Test-Path $BuildRootDir) -and -not (Get-ChildItem -Path $BuildRootDir -Force -ErrorAction SilentlyContinue)) {
    Remove-Item -Path $BuildRootDir -Force -ErrorAction SilentlyContinue
}

$UnpackedDir = Join-Path $DesktopDir "dist\Mixcoara"
$ExePath = Join-Path $UnpackedDir "Mixcoara.exe"
Invoke-CodeSign -TargetPath $ExePath

if (-not $SkipInstaller) {
    $IsccPath = Find-Iscc
    $IssPath = Join-Path $DesktopDir "installer\Mixcoara.iss"
    if ($IsccPath) {
        Write-Host "Compilando instalador con Inno Setup 6..."
        & $IsccPath "/DAppVersion=$AppVersion" $IssPath
        if ($LASTEXITCODE -ne 0) { throw "ISCC.exe falló (código $LASTEXITCODE)." }
        $SetupPath = Join-Path $DesktopDir "dist\installer\Mixcoara-Setup-$AppVersion.exe"
        Invoke-CodeSign -TargetPath $SetupPath
        if (-not $KeepUnpacked -and (Test-Path $UnpackedDir)) {
            Write-Host "Eliminando carpeta desempaquetada ($UnpackedDir) ya incluida en el instalador..."
            Remove-Item -Path $UnpackedDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        Write-Host ""
        Write-Host "Instalador listo: $SetupPath"
    } else {
        Write-Warning "No se encontró ISCC.exe (Inno Setup 6). Se conservó $UnpackedDir. Instala Inno Setup 6 o usa -SkipInstaller."
    }
} else {
    Write-Host ""
    Write-Host "Ejecutable listo (sin instalador): $ExePath"
}
