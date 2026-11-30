<#
  Installs PeaOps desktop/Start Menu shortcuts. The shortcuts run a VBScript
  launcher that starts the Docker stack with the console window hidden.
  Usage: powershell -ExecutionPolicy Bypass -File install-desktop-launcher.ps1
#>
param(
    [switch]$AllUsers,
    [string]$Url = "http://127.0.0.1:8080/"
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$vbs = Join-Path $PSScriptRoot "PeaOps.vbs"
$stop = Join-Path $PSScriptRoot "PeaOpsStop.vbs"
if (-not (Test-Path $vbs)) { throw "Missing launcher: $vbs" }

$shell = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = if ($AllUsers) {
    [Environment]::GetFolderPath("CommonPrograms")
} else {
    [Environment]::GetFolderPath("Programs")
}
$menu = Join-Path $programs "PeaOps"
New-Item -ItemType Directory -Force -Path $menu | Out-Null

function New-Link($path, $target, $arguments, $description) {
    $sc = $shell.CreateShortcut($path)
    $sc.TargetPath = "wscript.exe"
    $sc.Arguments = '"' + $target + '"' + $arguments
    $sc.WorkingDirectory = $PSScriptRoot
    $sc.Description = $description
    $sc.IconLocation = "$env:SystemRoot\System32\shell32.dll,167"
    $sc.Save()
}

New-Link (Join-Path $desktop "PeaOps.lnk") $vbs "" "Start PeaOps ERP (console hidden)"
New-Link (Join-Path $menu "Start PeaOps.lnk") $vbs "" "Start PeaOps ERP (console hidden)"
New-Link (Join-Path $menu "Stop PeaOps.lnk") $stop "" "Stop PeaOps ERP"

[Environment]::SetEnvironmentVariable("PEAOPS_URL", $Url, "User")

Write-Host "Desktop shortcut: $(Join-Path $desktop 'PeaOps.lnk')"
Write-Host "Start Menu folder: $menu"
Write-Host "PeaOps UI: $Url"
Write-Host "Logs: $(Join-Path $PSScriptRoot 'peaops-launcher.log')"
