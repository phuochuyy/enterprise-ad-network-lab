# winget for Ansible, as SYSTEM (issue #40). Dot-sourced by the role's tasks.
# - winget.exe is an MSIX app: SYSTEM has no execution alias for it, so it is called by its path,
#   newest App Installer first.
# - Its C++ runtime (VCLibs) is a separate framework package. A user who has App Installer gets it
#   through the package graph; SYSTEM does not, and winget exits with 0xC0000135 (DLL not found,
#   measured). Its folder goes first on PATH.
# - Exit codes, not text (the text is localized and has progress spinners):
#   https://github.com/microsoft/winget-cli/blob/master/doc/windows/package-manager/winget/returnCodes.md
$WingetNotInstalled = -1978335212    # 0x8A150014 NO_APPLICATIONS_FOUND
$WingetNoUpgrade    = -1978335189    # 0x8A15002B UPDATE_NOT_APPLICABLE
$WingetPolicy       = -1978335174    # 0x8A15003A blocked by Group Policy

function Get-NewestPackageFolder([string]$Filter) {
    Get-ChildItem 'C:\Program Files\WindowsApps' -Filter $Filter -Directory |
        Sort-Object { [version]($_.Name -split '_')[1] } | Select-Object -Last 1
}

function Initialize-Winget {
    $app = Get-NewestPackageFolder 'Microsoft.DesktopAppInstaller_*_x64__8wekyb3d8bbwe'
    $vclibs = Get-NewestPackageFolder 'Microsoft.VCLibs.140.00.UWPDesktop_*_x64__8wekyb3d8bbwe'
    if (-not $app -or -not $vclibs) { throw 'App Installer (winget) or its VCLibs framework is not installed' }
    $env:PATH = "$($vclibs.FullName);$env:PATH"
    $script:WingetExe = Join-Path $app.FullName 'winget.exe'
}

function Invoke-Winget([string[]]$Arguments) {
    $out = & $script:WingetExe @Arguments --disable-interactivity 2>&1 | Out-String
    $rc = $LASTEXITCODE
    if ($rc -eq $WingetPolicy) { throw "winget is disabled by Group Policy (CIS 18.10.18.1/18.10.18.7, see docs/hardening/cis-exceptions.yml)" }
    # Keep the last meaningful lines for the error message (no spinner frames).
    $tail = (($out -split "`r?`n") | Where-Object { $_ -match '\w{3}' } | Select-Object -Last 3) -join ' / '
    [pscustomobject]@{ Code = $rc; Hex = '0x{0:X8}' -f $rc; Tail = $tail }
}

function Test-WingetInstalled([string]$Id) {
    $r = Invoke-Winget @('list', '--id', $Id, '--exact', '--accept-source-agreements')
    if ($r.Code -eq 0) { return $true }
    if ($r.Code -eq $WingetNotInstalled) { return $false }
    throw "winget list $Id failed: $($r.Hex) $($r.Tail)"
}
