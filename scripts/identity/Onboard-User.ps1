<#
.SYNOPSIS
    Joiner (#44): create a new employee's account, the same way every time.

.DESCRIPTION
    Creates the user in their site's Users OU, with the groups of their job role and site from
    job-roles.json. Shares, drive maps and printers follow from the groups (AGDLP), so nothing
    else is set per user. The account gets a one-time password that must be changed at the
    first logon. The ticket number goes into the account's description (who asked, and when).

    Run from the admin workstation with RSAT (Active Directory module), as a member of the
    account operators' delegation or a domain admin. -WhatIf shows every change and makes none.
    SOP: docs/identity/onboarding.md.

.EXAMPLE
    .\Onboard-User.ps1 -GivenName 'Thi Binh' -Surname 'Tran' -Site Branch -JobRole Sales -Ticket HR-1042 -WhatIf
    Names may carry Vietnamese marks (type them as they are): the logon name is binh.tran either way.
    The file itself stays ASCII, so Windows PowerShell 5.1 reads it the same in any code page.

.OUTPUTS
    One object: SamAccountName, UserPrincipalName, DistinguishedName, Groups, InitialPassword.
    InitialPassword is a SecureString (generated unless -InitialPassword is given). Hand it over in
    person; it is never written to a file or a log.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$GivenName,
    [Parameter(Mandatory)][string]$Surname,
    [Parameter(Mandatory)][string]$Site,
    [Parameter(Mandatory)][string]$JobRole,
    [Parameter(Mandatory)][ValidatePattern('^[A-Z]+-\d+$')][string]$Ticket,
    [string]$Title,
    [string]$Manager,
    [string]$EmployeeId,
    [string]$ApprovedBy,
    [securestring]$InitialPassword,
    [string]$CatalogPath = (Join-Path $PSScriptRoot 'job-roles.json')
)
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory -Verbose:$false

$catalog = Get-Content -Raw -Path $CatalogPath | ConvertFrom-Json
$siteDef = $catalog.sites.$Site
$roleDef = $catalog.roles.$JobRole
if (-not $siteDef) { throw "Unknown site '$Site'. Known: $(($catalog.sites.PSObject.Properties.Name) -join ', ')" }
if (-not $roleDef) { throw "Unknown job role '$JobRole'. Known: $(($catalog.roles.PSObject.Properties.Name) -join ', ')" }
if ($roleDef.privileged -and -not $ApprovedBy) {
    throw "Job role '$JobRole' grants privileged access: give -ApprovedBy (the approver named in the ticket)."
}

# Vietnamese names to a plain ASCII logon name ("Binh" with its marks -> "binh").
function ConvertTo-Ascii([string]$Text) {
    # D with stroke is a letter of its own, not D plus a mark: map it first. Char codes, not
    # literals: Windows PowerShell 5.1 reads a script without a BOM in the ANSI code page.
    $d = $Text.Replace([char]0x0110, 'D').Replace([char]0x0111, 'd').Normalize([Text.NormalizationForm]::FormD)
    -join ($d.ToCharArray() | Where-Object {
        [Globalization.CharUnicodeInfo]::GetUnicodeCategory($_) -ne [Globalization.UnicodeCategory]::NonSpacingMark })
}
$first = (ConvertTo-Ascii ($GivenName.Trim() -split '\s+')[-1]).ToLower() -replace '[^a-z0-9]', ''
$last = (ConvertTo-Ascii ($Surname.Trim() -split '\s+')[0]).ToLower() -replace '[^a-z0-9]', ''
if (-not $first -or -not $last) { throw "Cannot build a logon name from '$GivenName' '$Surname'." }

if ($EmployeeId -and (Get-ADUser -Filter "employeeID -eq '$EmployeeId'")) {
    throw "Employee ID $EmployeeId already has an account: a returning employee is re-enabled by IT, not created again."
}
# given.surname, then given.surname2, 3... (sAMAccountName max 20 characters).
$base = "$first.$last"
if ($base.Length -gt 18) { $base = $base.Substring(0, 18) }
$sam = $base; $n = 1
while (Get-ADUser -Filter "sAMAccountName -eq '$sam'") { $n++; $sam = "$base$n" }

$domainDn = $catalog.domain_dn
$path = "$($siteDef.ou),$domainDn"
$upn = "$sam@$($catalog.upn_suffix)"
$groups = @($siteDef.group) + @($roleDef.groups)
$display = "$($GivenName.Trim()) $($Surname.Trim())"

if (-not $InitialPassword) {
    # 20 characters from all four classes: meets the domain policy (14, complexity).
    $sets = 'ABCDEFGHJKLMNPQRSTUVWXYZ', 'abcdefghijkmnopqrstuvwxyz', '23456789', '!#%+=?@'
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $pick = { param($s) $b = [byte[]]::new(4); $rng.GetBytes($b); $s[[BitConverter]::ToUInt32($b, 0) % $s.Length] }
    $chars = @(foreach ($s in $sets) { & $pick $s }) + @(1..16 | ForEach-Object { & $pick ($sets -join '') })
    $chars = $chars | Sort-Object { $b = [byte[]]::new(4); $rng.GetBytes($b); [BitConverter]::ToUInt32($b, 0) }
    $InitialPassword = ConvertTo-SecureString (-join $chars) -AsPlainText -Force
}

$attrs = @{
    Name = $sam; SamAccountName = $sam; UserPrincipalName = $upn; GivenName = $GivenName.Trim()
    Surname = $Surname.Trim(); DisplayName = $display; Path = $path; Department = $roleDef.department
    Office = $siteDef.office; Description = "Joined $(Get-Date -Format yyyy-MM-dd) - $Ticket"
    AccountPassword = $InitialPassword; ChangePasswordAtLogon = $true; Enabled = $true
}
if ($Title) { $attrs.Title = $Title }
if ($EmployeeId) { $attrs.EmployeeID = $EmployeeId }
if ($Manager) { $attrs.Manager = (Get-ADUser -Identity $Manager).DistinguishedName }
$extra = @{}
if ($ApprovedBy) { $extra.info = "Privileged role $JobRole approved by $ApprovedBy ($Ticket)" }

if ($PSCmdlet.ShouldProcess("$display as $upn in $path", "Create user (groups: $($groups -join ', '))")) {
    New-ADUser @attrs -OtherAttributes $(if ($extra.Count) { $extra } else { @{ info = "Created for $Ticket" } })
    foreach ($g in $groups) { Add-ADGroupMember -Identity $g -Members $sam }
}

[pscustomobject]@{
    SamAccountName    = $sam
    UserPrincipalName = $upn
    DistinguishedName = "CN=$sam,$path"
    Groups            = $groups
    InitialPassword   = $InitialPassword
    WhatIf            = [bool]$WhatIfPreference
}
