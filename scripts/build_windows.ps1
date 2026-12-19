$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

Write-Host "==> [1/3] Building React + TypeScript Frontend..."
$npmCli = "C:\Users\admin\AppData\Local\Programs\nodejs\node_modules\npm\bin\npm-cli.js"
Push-Location "$root\frontend"
if (Test-Path $npmCli) {
    & node $npmCli run build
} else {
    & npm run build
}
if ($LASTEXITCODE -ne 0) { Pop-Location; throw "Frontend build failed with exit code $LASTEXITCODE" }
Pop-Location

Write-Host "==> [2/3] Packaging Portable Windows Desktop App via PyInstaller..."
$py = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

& $py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name ArknightsTTSReader2 `
    --icon assets\app_icon.ico `
    --add-data "frontend\dist;frontend\dist" `
    --add-data "backend\db\migrations;backend\db\migrations" `
    --add-data "assets;assets" `
    --add-data "sidecar;sidecar" `
    --hidden-import=edge_tts `
    --hidden-import=websockets `
    --hidden-import=multipart `
    --hidden-import=python_multipart `
    --hidden-import=uvicorn.logging `
    --hidden-import=uvicorn.loops `
    --hidden-import=uvicorn.loops.auto `
    --hidden-import=uvicorn.protocols `
    --hidden-import=uvicorn.protocols.http `
    --hidden-import=uvicorn.protocols.http.auto `
    --hidden-import=uvicorn.protocols.websockets `
    --hidden-import=uvicorn.protocols.websockets.auto `
    --hidden-import=uvicorn.lifespan `
    --hidden-import=uvicorn.lifespan.on `
    main.py

Write-Host "==> [3/3] Linking local models & CUDA/ROCm runtimes (0-byte junctions)..."
$distDir = "$root\dist\ArknightsTTSReader2"
foreach ($dirName in @("models", "runtime_cuda", "runtime_rocm")) {
    $src = Join-Path $root $dirName
    $dst = Join-Path $distDir $dirName
    if ((Test-Path $src) -and -not (Test-Path $dst)) {
        New-Item -ItemType Junction -Path $dst -Target $src | Out-Null
        Write-Host "Linked $dirName -> $dst"
    }
}

Write-Host "Build completed -> $distDir\ArknightsTTSReader2.exe"
