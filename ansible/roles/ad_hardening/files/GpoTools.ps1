# GPO helpers for role ad_hardening, prepended to its win_powershell scripts on the forest root DC.
# Security templates (GptTmpl.inf) and advanced audit (audit.csv) have no cmdlet: the file is
# written to the GPO's Machine folder in SYSVOL, its client-side extension is registered in
# gPCMachineExtensionNames, and the computer version is bumped in AD and GPT.INI so clients apply
# it at the next refresh. Every function is idempotent and sets $script:LabChanged on a change.
$script:LabChanged = $false

function Get-LabGpo([string]$Name, [string]$Status) {
    $gpo = Get-GPO -Name $Name -ErrorAction SilentlyContinue
    if (-not $gpo) {
        $gpo = New-GPO -Name $Name -Comment 'Managed by Ansible (role ad_hardening)'
        $script:LabChanged = $true
    }
    if ($Status -and $gpo.GpoStatus -ne $Status) { $gpo.GpoStatus = $Status; $script:LabChanged = $true }
    $gpo
}

# -First: link order 1 on every target, ahead of a built-in GPO defining the same settings.
function Set-LabGpoLink($Gpo, [string[]]$Targets, [switch]$First) {
    foreach ($t in $Targets) {
        $link = (Get-GPInheritance -Target $t).GpoLinks | Where-Object GpoId -eq $Gpo.Id
        if (-not $link) {
            New-GPLink -Guid $Gpo.Id -Target $t | Out-Null
            $script:LabChanged = $true
            $link = (Get-GPInheritance -Target $t).GpoLinks | Where-Object GpoId -eq $Gpo.Id
        }
        if ($First -and $link.Order -ne 1) {
            Set-GPLink -Guid $Gpo.Id -Target $t -Order 1 | Out-Null
            $script:LabChanged = $true
        }
    }
}

function Set-LabGpoRegistryValue($Gpo, [string]$Key, [string]$ValueName, [string]$Type, $Value) {
    $cur = Get-GPRegistryValue -Guid $Gpo.Id -Key $Key -ValueName $ValueName -ErrorAction SilentlyContinue
    $want = if ($Type -eq 'DWord') { [int]$Value } else { [string]$Value }
    if ($null -eq $cur -or $cur.Type -ne $Type -or $cur.Value -ne $want) {
        # Each call rewrites Registry.pol in SYSVOL; hundreds in a row meet the file still held by
        # the previous write's readers (DFSR, antivirus) - measured: E_ACCESSDENIED on a random
        # value, a different one on every run. Retry with a short backoff.
        for ($try = 1; ; $try++) {
            try { Set-GPRegistryValue -Guid $Gpo.Id -Key $Key -ValueName $ValueName -Type $Type -Value $want | Out-Null; break }
            catch [UnauthorizedAccessException] {
                if ($try -ge 6) { throw "$($Gpo.DisplayName): $Key\$ValueName = '$want': $($_.Exception.Message) ($try tries)" }
                Start-Sleep -Milliseconds (500 * $try)
            }
        }
        $script:LabChanged = $true
    }
}

# Adds the {CSE}{tool} pair to gPCMachineExtensionNames (kept sorted, as GPMC writes it) and bumps
# the computer half (low 16 bits) of the version, in AD and in GPT.INI.
function Update-LabGpoMachineVersion($Gpo, [string]$Cse, [string]$Tool) {
    $dn = "CN={$($Gpo.Id)},CN=Policies,CN=System,$((Get-ADDomain).DistinguishedName)"
    $o = Get-ADObject -Identity $dn -Properties gPCMachineExtensionNames, versionNumber
    $map = @{}
    foreach ($m in [regex]::Matches([string]$o.gPCMachineExtensionNames, '\[([^\]]+)\]')) {
        $guids = @([regex]::Matches($m.Groups[1].Value, '\{[0-9A-Fa-f-]+\}') | ForEach-Object { $_.Value.ToUpper() })
        $map[$guids[0]] = @($guids | Select-Object -Skip 1)
    }
    $Cse = $Cse.ToUpper(); $Tool = $Tool.ToUpper()
    $map[$Cse] = @(@($map[$Cse]) + $Tool | Where-Object { $_ } | Select-Object -Unique)
    $keys = [string[]]@($map.Keys); [Array]::Sort($keys, [StringComparer]::OrdinalIgnoreCase)
    $ext = ($keys | ForEach-Object {
        $tools = [string[]]@($map[$_]); [Array]::Sort($tools, [StringComparer]::OrdinalIgnoreCase)
        '[' + $_ + ($tools -join '') + ']'
    }) -join ''
    $version = [int]$o.versionNumber + 1
    Set-ADObject -Identity $dn -Replace @{ gPCMachineExtensionNames = $ext; versionNumber = $version }
    Set-Content -Path "C:\Windows\SYSVOL\domain\Policies\{$($Gpo.Id)}\GPT.INI" -Value "[General]`r`nVersion=$version" -Encoding Ascii
}

# Writes Machine\<RelPath> when its content differs; Encoding: Unicode (GptTmpl.inf) or Ascii (audit.csv).
function Set-LabGpoMachineFile($Gpo, [string]$RelPath, [string]$Content, [string]$Encoding, [string]$Cse, [string]$Tool) {
    $file = Join-Path "C:\Windows\SYSVOL\domain\Policies\{$($Gpo.Id)}\Machine" $RelPath
    $current = if (Test-Path $file) { Get-Content -Raw -Path $file -Encoding $Encoding } else { $null }
    if ($current -ne $Content) {
        New-Item -ItemType Directory -Force -Path (Split-Path $file) | Out-Null
        Set-Content -Path $file -Value $Content -Encoding $Encoding -NoNewline
        Update-LabGpoMachineVersion -Gpo $Gpo -Cse $Cse -Tool $Tool
        $script:LabChanged = $true
    }
}

# Security template (Security Settings CSE) from account settings ([System Access], e.g.
# NewGuestName), privilege rights and registry values. Keys are sorted: the text is deterministic.
function New-LabSecurityTemplate([hashtable]$PrivilegeRights, [string[]]$RegistryValues, [hashtable]$SystemAccess = @{}) {
    $lines = @('[Unicode]', 'Unicode=yes', '[Version]', 'signature="$CHICAGO$"', 'Revision=1')
    if ($SystemAccess.Count) {
        $lines += '[System Access]'
        $lines += $SystemAccess.Keys | Sort-Object | ForEach-Object { "$_ = $($SystemAccess[$_])" }
    }
    if ($PrivilegeRights.Count) {
        $lines += '[Privilege Rights]'
        $lines += $PrivilegeRights.Keys | Sort-Object | ForEach-Object { "$_ = $($PrivilegeRights[$_])" }
    }
    if ($RegistryValues) { $lines += '[Registry Values]'; $lines += $RegistryValues }
    ($lines -join "`r`n") + "`r`n"
}

# Client-side extension + snap-in pairs, splatted into Set-LabGpoMachineFile (@LabCseSecurity).
$LabCseSecurity = @{ Cse = '{827D319E-6EAC-11D2-A4EA-00C04F79F83A}'; Tool = '{803E14A0-B4FB-11D0-A0D0-00A0C90F574B}' }
$LabCseAudit    = @{ Cse = '{F3CCC681-B74C-4060-9F26-CD84525DCA2A}'; Tool = '{0F3F3735-573D-9804-99E4-AB2A69BA5FD4}' }
