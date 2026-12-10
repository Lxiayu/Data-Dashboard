# 构建 Windows 便携包（PyInstaller onedir）。构建机需 uv + Python 3.14：
#   powershell -ExecutionPolicy Bypass -File scripts/build_win.ps1
# 产物：dist/LocalizationDashboard/ 与 dist/LocalizationDashboard-win-x64.zip
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
uv run --with pyinstaller pyinstaller packaging/dashboard.spec --noconfirm --distpath dist --workpath build
# 使用说明放 exe 旁（PyInstaller 6.x 的 datas 一律进 _internal，故构建后复制；
# 命令用通配符取文件名：PS 5.1 按 ANSI 读无 BOM UTF-8，中文字面量会乱码）
Copy-Item (Get-ChildItem "packaging" -Filter "*.txt")[0].FullName "dist/LocalizationDashboard/" -Force
$zip = "dist/LocalizationDashboard-win-x64.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist/LocalizationDashboard" -DestinationPath $zip
Write-Host "打包完成：$zip"