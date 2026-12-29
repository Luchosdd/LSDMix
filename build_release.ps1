param(
    [string]$Version = "1.1.1"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$VenvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$VenvPip = Join-Path $PSScriptRoot ".venv\Scripts\pip.exe"
$EngineBin = Join-Path $PSScriptRoot "engine\target\release\lsdmix-engine.exe"

if (-not (Test-Path $VenvPython)) {
    throw "No se encontro .venv en $PSScriptRoot"
}
if (-not (Test-Path $EngineBin)) {
    throw "No se encontro $EngineBin. Compila primero con: cd engine; cargo build --release"
}

Write-Host "[1/4] Verificando PyInstaller..." -ForegroundColor Cyan
$PyInstallerExe = Join-Path $PSScriptRoot ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstallerExe)) {
    Write-Host "Instalando PyInstaller en .venv..." -ForegroundColor Yellow
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $VenvPip install pyinstaller
    $pipRc = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pipRc -ne 0) { throw "Error instalando PyInstaller" }
}

Write-Host "[2/4] Limpiando compilaciones previas..." -ForegroundColor Cyan
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build", "dist", "LSDMix.spec"

Write-Host "[3/4] Empaquetando LSDMix.exe (modo portable)..." -ForegroundColor Cyan
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $VenvPython -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --noconsole `
    --name "LSDMix" `
    --icon "app.ico" `
    --contents-directory "_internal" `
    --hidden-import "lsdmix.ui_window" `
    --hidden-import "pystray._win32" `
    --hidden-import "PIL._tkinter_finder" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    --hidden-import "webview.platforms.winforms" `
    --hidden-import "webview.platforms.edgechromium" `
    --exclude-module "PIL._avif" `
    --exclude-module "PIL._webp" `
    --exclude-module "PIL._imagingft" `
    --exclude-module "PIL._imagingcms" `
    --exclude-module "PIL._imagingmorph" `
    --exclude-module "watchfiles" `
    --exclude-module "yaml" `
    --exclude-module "dotenv" `
    --exclude-module "pytest" `
    --exclude-module "unittest" `
    "run.py"
$pyiRc = $LASTEXITCODE
$ErrorActionPreference = $prevEap

if ($pyiRc -ne 0) { throw "PyInstaller fallo con codigo $pyiRc" }

Write-Host "[4/4] Copiando motor Rust, modelos IA, UI y presets..." -ForegroundColor Cyan
$OutDir = Join-Path $PSScriptRoot "dist\LSDMix"

Copy-Item $EngineBin (Join-Path $OutDir "lsdmix-engine.exe")
Copy-Item (Join-Path $PSScriptRoot "app.ico") (Join-Path $OutDir "app.ico")
Copy-Item (Join-Path $PSScriptRoot "LICENSE") (Join-Path $OutDir "LICENSE")
Copy-Item (Join-Path $PSScriptRoot "README.md") (Join-Path $OutDir "README.md")
Copy-Item (Join-Path $PSScriptRoot "Restaurar_Audio_Emergencia.bat") (Join-Path $OutDir "Restaurar_Audio_Emergencia.bat")

# Official .NET Framework 4.x config so CLR allows loading pythonnet/WebView2 DLLs extracted from downloaded ZIPs
$DotNetConfig = @"
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true" />
  </runtime>
</configuration>
"@
[System.IO.File]::WriteAllText(
    (Join-Path $OutDir "LSDMix.exe.config"),
    $DotNetConfig,
    (New-Object System.Text.UTF8Encoding($false))
)

Copy-Item -Recurse (Join-Path $PSScriptRoot "ui") (Join-Path $OutDir "ui")
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $OutDir "ui\assets\lsdmix_brand.jpg")
Copy-Item -Recurse (Join-Path $PSScriptRoot "models") (Join-Path $OutDir "models")

# Trim unused heavy Pillow binary codecs if pulled by PyInstaller's hook
$PilInternal = Join-Path $OutDir "_internal\PIL"
if (Test-Path $PilInternal) {
    Get-ChildItem $PilInternal -File | Where-Object {
        $_.Name -match '^(_avif|_webp|_imagingft|_imagingcms|_imagingmorph)\.'
    } | Remove-Item -Force -ErrorAction SilentlyContinue
}

$PresetsOut = Join-Path $OutDir "presets"
New-Item -ItemType Directory -Force -Path $PresetsOut | Out-Null
Copy-Item (Join-Path $PSScriptRoot "presets\catalog_curated.json") (Join-Path $PresetsOut "catalog_curated.json")
if (Test-Path (Join-Path $PSScriptRoot "presets\user_profile.json")) {
    Copy-Item (Join-Path $PSScriptRoot "presets\user_profile.json") (Join-Path $PresetsOut "user_profile.json")
}

$ZipPath = Join-Path $PSScriptRoot "dist\LSDMix_v${Version}_Portable.zip"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path $OutDir -DestinationPath $ZipPath -CompressionLevel Optimal

$SizeMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host ""
Write-Host "Release generado correctamente:" -ForegroundColor Green
Write-Host "  Carpeta: $OutDir"
Write-Host "  ZIP:     $ZipPath ($SizeMB MB)"
