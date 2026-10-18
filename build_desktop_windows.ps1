# 先在构建目录生成便携包，再只更新 EXE 和专用运行目录，保留本地业务数据。
$ErrorActionPreference = "Stop"
$projectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path

Push-Location $projectDirectory
try {
    python -c "import webview, PyInstaller"
    if ($LASTEXITCODE -ne 0) {
        throw "桌面构建依赖未安装，请执行：python -m pip install -r requirements-desktop.txt"
    }
    $packageDirectory = Join-Path $projectDirectory "build\desktop-package"
    python -m PyInstaller --noconfirm --clean --distpath $packageDirectory ".\toolUnRar-Desktop.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "桌面客户端构建失败"
    }
    $releaseDirectory = Join-Path $projectDirectory "dist"
    $releaseExecutable = Join-Path $releaseDirectory "toolUnRar-Desktop.exe"
    $runningDesktop = Get-CimInstance Win32_Process -Filter "Name = 'toolUnRar-Desktop.exe'" |
        Where-Object { $_.ExecutablePath -eq $releaseExecutable }
    if ($runningDesktop) {
        throw "新版已生成，请先关闭正在运行的桌面窗口，然后重新执行本构建脚本。旧版和数据尚未改动。"
    }
    $builtDirectory = Join-Path $packageDirectory "toolUnRar-Desktop"
    $releaseRuntime = Join-Path $releaseDirectory "_desktop_runtime"
    New-Item -ItemType Directory -Path $releaseRuntime -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $builtDirectory "_desktop_runtime") -Force |
        Copy-Item -Destination $releaseRuntime -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $builtDirectory "toolUnRar-Desktop.exe") -Destination $releaseExecutable -Force
    Write-Host "桌面客户端构建完成：$projectDirectory\dist\toolUnRar-Desktop.exe"
    Write-Host "运行目录：$releaseRuntime（移动程序时请与 EXE 一起保留）"
}
finally {
    Pop-Location
}
