param(
    [string]$ExePath = "",
    [string]$InstallDir = "",
    [string]$Version = "",
    [int]$SizeKB = 0,
    [string]$Repo = "",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\MultiAIDebate"
$appKey = "HKCU:\Software\MultiAIDebate"

if ($Remove) {
    Remove-Item -Path $key -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -Path $appKey -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "已移除卸载登记"
    exit 0
}

if ([string]::IsNullOrWhiteSpace($ExePath) -or -not (Test-Path -LiteralPath $ExePath)) {
    Write-Error "找不到程序：$ExePath"
    exit 1
}
$ExePath = (Resolve-Path -LiteralPath $ExePath).Path
if ([string]::IsNullOrWhiteSpace($InstallDir)) { $InstallDir = Split-Path -Parent $ExePath }
if ($SizeKB -le 0) { $SizeKB = [int]((Get-Item -LiteralPath $ExePath).Length / 1024) }
if ([string]::IsNullOrWhiteSpace($Version)) { $Version = "0.0.0" }

New-Item -Path $key -Force | Out-Null
$q = [char]34
$props = [ordered]@{
    DisplayName          = "多AI辩论"
    DisplayVersion       = $Version
    Publisher            = "多AI辩论"
    DisplayIcon          = "$ExePath,0"
    InstallLocation      = $InstallDir
    UninstallString      = "$q$ExePath$q --uninstall"
    QuietUninstallString = "$q$ExePath$q --uninstall --silent"
    EstimatedSize        = [int]$SizeKB
    InstallDate          = (Get-Date -Format "yyyyMMdd")
    NoModify             = 1
    NoRepair             = 1
    Comments             = "本地多模型圆桌：多个 AI 轮流发言的辩论工具"
}
if (-not [string]::IsNullOrWhiteSpace($Repo)) {
    $props["URLInfoAbout"] = "https://github.com/$Repo"
    $props["HelpLink"] = "https://github.com/$Repo/issues"
}
foreach ($name in $props.Keys) {
    $kind = "String"
    if ($props[$name] -is [int]) { $kind = "DWord" }
    New-ItemProperty -Path $key -Name $name -Value $props[$name] -PropertyType $kind -Force | Out-Null
}

New-Item -Path $appKey -Force | Out-Null
New-ItemProperty -Path $appKey -Name Version -Value $Version -PropertyType String -Force | Out-Null
New-ItemProperty -Path $appKey -Name InstallDir -Value $InstallDir -PropertyType String -Force | Out-Null
New-ItemProperty -Path $appKey -Name Repo -Value $Repo -PropertyType String -Force | Out-Null

Write-Host "已登记卸载信息：多AI辩论 $Version（控制面板「程序和功能」与 360 软件管家可见）"
