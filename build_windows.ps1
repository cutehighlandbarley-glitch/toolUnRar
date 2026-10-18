$ErrorActionPreference = "Stop"
$projectDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$distDirectory = Join-Path $projectDirectory "dist"
$backupDirectory = Join-Path (
    [System.IO.Path]::GetTempPath()
) ("toolUnRar-build-" + [System.Guid]::NewGuid().ToString("N"))
$restoreSucceeded = $false

Push-Location $projectDirectory
try {
    New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
    if (Test-Path -LiteralPath $distDirectory) {
        Get-ChildItem -LiteralPath $distDirectory -Force |
            Where-Object { $_.Name -ne "toolUnRar-Launcher.exe" } |
            ForEach-Object {
                Copy-Item -LiteralPath $_.FullName -Destination $backupDirectory `
                    -Recurse -Force
            }
    }
    python -c "import PyInstaller" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "尚未安装 PyInstaller，请先执行：python -m pip install pyinstaller"
    }
    python -m PyInstaller --noconfirm --clean ".\toolUnRar-Launcher.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "Windows EXE 构建失败"
    }
    Write-Host "构建完成：$projectDirectory\dist\toolUnRar-Launcher.exe"
}
finally {
    if (Test-Path -LiteralPath $backupDirectory) {
        New-Item -ItemType Directory -Path $distDirectory -Force | Out-Null
        Get-ChildItem -LiteralPath $backupDirectory -Force |
            ForEach-Object {
                Copy-Item -LiteralPath $_.FullName -Destination $distDirectory `
                    -Recurse -Force
            }
        $restoreSucceeded = $true
    }
    Pop-Location
    if ($restoreSucceeded) {
        $resolvedBackup = [System.IO.Path]::GetFullPath($backupDirectory)
        $resolvedTemp = [System.IO.Path]::GetFullPath(
            [System.IO.Path]::GetTempPath()
        ).TrimEnd([System.IO.Path]::DirectorySeparatorChar) + `
            [System.IO.Path]::DirectorySeparatorChar
        if (-not $resolvedBackup.StartsWith(
            $resolvedTemp,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
            throw "拒绝删除不在临时目录中的构建备份：$resolvedBackup"
        }
        Remove-Item -LiteralPath $resolvedBackup -Recurse -Force
    }
}
