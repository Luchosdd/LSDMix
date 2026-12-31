param(
    [string]$Version = "1.2.0",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$VenvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$VenvPip = Join-Path $PSScriptRoot ".venv\Scripts\pip.exe"
$EngineBin = Join-Path $PSScriptRoot "engine\target\release\lsdmix-engine.exe"
$IssPath = Join-Path $PSScriptRoot "installer\LSDMix.iss"

if (-not (Test-Path $VenvPython)) {
    throw "No se encontro .venv en $PSScriptRoot"
}
if (-not (Test-Path $EngineBin)) {
    throw "No se encontro $EngineBin. Compila primero con: cd engine; cargo build --release"
}

Write-Host "[1/6] Verificando PyInstaller..." -ForegroundColor Cyan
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

Write-Host "[2/6] Limpiando compilaciones previas..." -ForegroundColor Cyan
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue "build", "dist", "LSDMix.spec"

Write-Host "[3/6] Empaquetando LSDMix.exe..." -ForegroundColor Cyan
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

Write-Host "[4/6] Copiando motor Rust, modelos IA, UI y presets..." -ForegroundColor Cyan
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

# Safety: ensure no stale flags linger
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $OutDir "installed.flag")
Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $OutDir "portable.flag")

Write-Host "[5/6] Generando paquete portable ZIP (con portable.flag)..." -ForegroundColor Cyan
$PortableFlag = Join-Path $OutDir "portable.flag"
[System.IO.File]::WriteAllText(
    $PortableFlag,
    "portable`n",
    (New-Object System.Text.UTF8Encoding($false))
)

$ZipPath = Join-Path $PSScriptRoot "dist\LSDMix_v${Version}_Portable.zip"
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path $OutDir -DestinationPath $ZipPath -CompressionLevel Optimal

# Remove portable.flag immediately so the installer never packs it
Remove-Item -Force -ErrorAction SilentlyContinue $PortableFlag

$Artifacts = @($ZipPath)
$SetupPath = $null

if (-not $SkipInstaller) {
    $IsccCmd = Get-Command iscc -ErrorAction SilentlyContinue
    $Iscc = if ($IsccCmd) { $IsccCmd.Source } else { $null }
    if (-not $Iscc) {
        $Candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        foreach ($cand in $Candidates) {
            if ($cand -and (Test-Path $cand)) {
                $Iscc = $cand
                break
            }
        }
    }

    if ($Iscc) {
        Write-Host "[6/6] Compilando instalador Inno Setup ($Iscc)..." -ForegroundColor Cyan
        & $Iscc "/DMyAppVersion=$Version" $IssPath
        if ($LASTEXITCODE -ne 0) {
            throw "Inno Setup fallo con codigo $LASTEXITCODE"
        }
        $CandidateSetup = Join-Path $PSScriptRoot "dist\LSDMix_v${Version}_Setup.exe"
        if (Test-Path $CandidateSetup) {
            $SetupPath = $CandidateSetup
            $Artifacts += $SetupPath
        } else {
            throw "No se encontro el instalador esperado: $CandidateSetup"
        }
    } else {
        Write-Host "[6/6] AVISO: Inno Setup 6 (ISCC.exe) no encontrado. Se omitio el instalador Setup.exe." -ForegroundColor Yellow
        Write-Host "      Instalalo con: winget install --id JRSoftware.InnoSetup" -ForegroundColor Yellow
    }
} else {
    Write-Host "[6/6] Omitiendo instalador Setup.exe (-SkipInstaller activo)." -ForegroundColor Yellow
}

$SumsPath = Join-Path $PSScriptRoot "dist\SHA256SUMS.txt"
$SumLines = @()
foreach ($art in $Artifacts) {
    $hash = (Get-FileHash -Path $art -Algorithm SHA256).Hash.ToLowerInvariant()
    $fname = Split-Path -Leaf $art
    $SumLines += "$hash  $fname"
}
[System.IO.File]::WriteAllText(
    $SumsPath,
    (($SumLines -join "`n") + "`n"),
    (New-Object System.Text.UTF8Encoding($false))
)

$ZipMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host ""
Write-Host "Release generado correctamente:" -ForegroundColor Green
Write-Host "  Carpeta:     $OutDir"
Write-Host "  Portable:    $ZipPath ($ZipMB MB)"
if ($SetupPath) {
    $SetupMB = [math]::Round((Get-Item $SetupPath).Length / 1MB, 2)
    Write-Host "  Instalador:  $SetupPath ($SetupMB MB)"
}
Write-Host "  SHA-256:     $SumsPath"
