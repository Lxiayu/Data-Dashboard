# 构建 Windows 便携包（PyInstaller onedir）。构建机需 uv + Python 3.14：
#   powershell -ExecutionPolicy Bypass -File scripts/build_win.ps1
# 产物：dist/LocalizationDashboard/ 与 dist/LocalizationDashboard-win-x64.zip
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
uv run --with pyinstaller pyinstaller packaging/dashboard.spec --noconfirm --distpath dist --workpath build
$zip = "dist/LocalizationDashboard-win-x64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist/LocalizationDashboard" -DestinationPath $zip
Write-Host "打包完成：$zip"