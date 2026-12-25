param(
    [string]$ExePath = "",
    [switch]$NoDesktop,
    [switch]$NoStartMenu
)
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ExePath)) {
    $root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
    $ExePath = Join-Path $root "dist\MultiAIDebate.exe"
}
if (-not (Test-Path $ExePath)) {
    Write-Error "找不到程序：$ExePath，请先双击 build\windows\build_windows.bat 完成打包"
    exit 1
}
if ($NoDesktop -and $NoStartMenu) {
    Write-Host "已按选择跳过全部快捷方式"
    exit 0
}
$ExePath = (Resolve-Path $ExePath).Path
$workDir = Split-Path $ExePath
$made = @()

$shell = New-Object -ComObject WScript.Shell

if (-not $NoDesktop) {
    # 桌面快捷方式
    $desktop = [Environment]::GetFolderPath("Desktop")
    $lnk1 = $shell.CreateShortcut((Join-Path $desktop "多AI辩论.lnk"))
    $lnk1.TargetPath = $ExePath
    $lnk1.WorkingDirectory = $workDir
    $lnk1.IconLocation = $ExePath
    $lnk1.Description = "多AI辩论 · 本地多模型圆桌"
    $lnk1.Save()
    $made += "桌面"
}

if (-not $NoStartMenu) {
    # 开始菜单快捷方式
    $programs = [Environment]::GetFolderPath("Programs")
    $lnk2 = $shell.CreateShortcut((Join-Path $programs "多AI辩论.lnk"))
    $lnk2.TargetPath = $ExePath
    $lnk2.WorkingDirectory = $workDir
    $lnk2.IconLocation = $ExePath
    $lnk2.Description = "多AI辩论 · 本地多模型圆桌"
    $lnk2.Save()
    $made += "开始菜单"
}

Write-Host ("已创建快捷方式（多AI辩论）：" + ($made -join " + "))
