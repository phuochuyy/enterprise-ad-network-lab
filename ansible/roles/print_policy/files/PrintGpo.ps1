# GPO helpers for role print_policy (after GpoTools.ps1 of role ad_hardening).

# Security filtering: the GPO applies to the members of $Group only. Authenticated Users keep
# Read (not Apply): since MS16-072 user policy is read in the computer's context, and a GPO the
# computer cannot read is skipped as a whole.
function Set-LabGpoFilter($Gpo, [string]$Group) {
    $perm = Get-GPPermission -Guid $Gpo.Id -TargetName $Group -TargetType Group -ErrorAction SilentlyContinue
    if (-not $perm -or $perm.Permission -ne 'GpoApply') {
        Set-GPPermission -Guid $Gpo.Id -TargetName $Group -TargetType Group -PermissionLevel GpoApply | Out-Null
        $script:LabChanged = $true
    }
    $au = Get-GPPermission -Guid $Gpo.Id -TargetName 'Authenticated Users' -TargetType Group -ErrorAction SilentlyContinue
    if (-not $au -or $au.Permission -ne 'GpoRead') {
        Set-GPPermission -Guid $Gpo.Id -TargetName 'Authenticated Users' -TargetType Group -PermissionLevel GpoRead -Replace | Out-Null
        $script:LabChanged = $true
    }
}

# A user logon script, run by powershell.exe from the GPO's folder in SYSVOL (scripts.ini, as GPMC
# writes it: UTF-16). -ExecutionPolicy Bypass for this one file: Windows clients default to
# Restricted, and the file sits where only Domain Admins can write. Anything else the GPO's user half
# held (an earlier Printers.xml) is removed; the user half's version goes up when a file changes.
function Set-LabGpoUserLogonScript($Gpo, [string]$FileName, [string]$Content) {
    $domain = (Get-ADDomain).DNSRoot
    $dir = "C:\Windows\SYSVOL\domain\Policies\{$($Gpo.Id)}"
    $unc = "\\$domain\SysVol\$domain\Policies\{$($Gpo.Id)}\User\Scripts\Logon\$FileName"
    $ini = "[Logon]`r`n0CmdLine=powershell.exe`r`n0Parameters=-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$unc`"`r`n"
    $files = @(
        @{ Path = "$dir\User\Scripts\Logon\$FileName"; Text = $Content; Enc = (New-Object Text.UTF8Encoding $true) },
        @{ Path = "$dir\User\Scripts\scripts.ini"; Text = $ini; Enc = (New-Object Text.UnicodeEncoding $false, $true) })
    $changed = $false
    foreach ($f in $files) {
        $cur = if (Test-Path $f.Path) { [IO.File]::ReadAllText($f.Path) } else { $null }
        if ($cur -ne $f.Text) {
            New-Item -ItemType Directory -Force -Path (Split-Path $f.Path) | Out-Null
            [IO.File]::WriteAllText($f.Path, $f.Text, $f.Enc); $changed = $true
        }
    }
    if (Test-Path "$dir\User\Preferences") { Remove-Item "$dir\User\Preferences" -Recurse -Force; $changed = $true }
    $dn = "CN={$($Gpo.Id)},CN=Policies,CN=System,$((Get-ADDomain).DistinguishedName)"
    $o = Get-ADObject -Identity $dn -Properties versionNumber, gPCUserExtensionNames
    $ext = '[{42B5FAAE-6536-11D2-AE5A-0000F87571E3}{40B66650-4972-11D1-A7CA-0000F87571E3}]'
    if ($changed -or $o.gPCUserExtensionNames -ne $ext) {
        $version = [int]$o.versionNumber + 65536
        Set-ADObject -Identity $dn -Replace @{ gPCUserExtensionNames = $ext; versionNumber = $version }
        Set-Content -Path "$dir\GPT.INI" -Value "[General]`r`nVersion=$version" -Encoding Ascii
        $script:LabChanged = $true
    }
}

# A multi-string registry value (Set-LabGpoRegistryValue compares single values only).
function Set-LabGpoMultiString($Gpo, [string]$Key, [string]$ValueName, [string[]]$Value) {
    $cur = Get-GPRegistryValue -Guid $Gpo.Id -Key $Key -ValueName $ValueName -ErrorAction SilentlyContinue
    if ($null -eq $cur -or $cur.Type -ne 'MultiString' -or (@($cur.Value) -join '|') -ne ($Value -join '|')) {
        Set-GPRegistryValue -Guid $Gpo.Id -Key $Key -ValueName $ValueName -Type MultiString -Value $Value | Out-Null
        $script:LabChanged = $true
    }
}
