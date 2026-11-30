<#
  Removes the PeaOps desktop/Start Menu shortcuts created by
  install-desktop-launcher.ps1. Repository files and Docker data are retained.
  Usage: powershell -ExecutionPolicy Bypass -File uninstall-desktop-launcher.ps1
#>
param([switch]$AllUsers)

$ErrorActionPreference = "Stop"
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = if ($AllUsers) { [Environment]::GetFolderPath("CommonPrograms") } else { [Environment]::GetFolderPath("Programs") }
$menu = Join-Path $programs "PeaOps"

foreach ($path in @(
    (Join-Path $desktop "PeaOps.lnk"),
    (Join-Path $desktop "Stop PeaOps.lnk"),
    (Join-Path $menu "Start PeaOps.lnk"),
    (Join-Path $menu "Stop PeaOps.lnk")
)) {
    if (Test-Path $path) { Remove-Item $path -Force; Write-Host "Removed: $path" }
}
if (Test-Path $menu) {
    if (-not (Get-ChildItem $menu -Force)) { Remove-Item $menu -Force; Write-Host "Removed: $menu" }
}
if ([Environment]::GetEnvironmentVariable("PEAOPS_URL", "User")) {
    [Environment]::SetEnvironmentVariable("PEAOPS_URL", $null, "User")
    Write-Host "Removed user environment variable PEAOPS_URL."
}
Write-Host "PeaOps shortcuts uninstalled. Docker data and the repository were not touched."
