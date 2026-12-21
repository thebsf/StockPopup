$ErrorActionPreference = "Stop"

python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing PyInstaller (6.x)..."
    python -m pip install "pyinstaller>=6.0,<7.0"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "Running unit tests..."
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (Get-Process -Name "桌面实时行情" -ErrorAction SilentlyContinue) {
    Write-Error "检测到 桌面实时行情.exe 正在运行，请先退出程序后再执行打包。"
    exit 1
}

Write-Host "Building single-file Windows exe..."
python -m PyInstaller --noconfirm --clean "桌面实时行情.spec"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "Done. Use dist\桌面实时行情.exe"
