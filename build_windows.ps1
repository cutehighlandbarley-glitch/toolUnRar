# 在独立目录完成打包与自检。指定 -PackageOnly 时不会更新本机 dist。
param(
    [switch]$PackageOnly,
    [switch]$WithNative
)

$ErrorActionPreference = "Stop"
$scriptPath = Join-Path $PSScriptRoot "scripts\build_release.py"
$buildArgs = @($scriptPath, "--target", "Launcher")
if (-not $PackageOnly) { $buildArgs += "--install" }
if ($WithNative) { $buildArgs += "--with-native" }
& python -X utf8 @buildArgs
if ($LASTEXITCODE -ne 0) {
    throw "Windows 构建或自检失败，请查看上方错误。"
}
