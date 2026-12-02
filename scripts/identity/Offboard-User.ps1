<#
.SYNOPSIS
    Leaver (#44): close an employee's access the same way every time, and keep what is needed to
    hand their work over or bring them back.

.DESCRIPTION
    In this order:
      1. record the groups the user is in (the account's notes, "info"): the handover and an undo;
      2. disable the account and set an unknown random password;
      3. remove every group but Domain Users: shares, drives and printers go with them (AGDLP);
      4. move the account to the Leavers OU, with the ticket in its description.
    The account is kept, not deleted: files the user owned stay attributable, and the manager
    decides what happens to them (docs/identity/offboarding.md). Deletion after the retention
    period is a separate, reviewed step; the AD Recycle Bin can still restore it after that.

    Tier 0 accounts (OU=Admin, Domain Admins) are refused: they follow the Tier 0 process.
    -WhatIf shows every change and makes none.

.EXAMPLE
    .\Offboard-User.ps1 -Identity binh.tran -Ticket HR-1077 -WhatIf
    .\Offboard-User.ps1 -Identity binh.tran -Ticket HR-1077
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$Identity,
    [Parameter(Mandatory)][ValidatePattern('^[A-Z]+-\d+$')][string]$Ticket,
    [string]$CatalogPath = (Join-Path $PSScriptRoot 'job-roles.json')
)
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory -Verbose:$false

$catalog = Get-Content -Raw -Path $CatalogPath | ConvertFrom-Json
$leavers = "$($catalog.leavers_ou),$($catalog.domain_dn)"
$u = Get-ADUser -Identity $Identity -Properties MemberOf, Manager, Description, info, adminCount
if ($u.DistinguishedName -like "*,OU=Admin,*" -or $u.adminCount -eq 1) {
    throw "$($u.SamAccountName) is a Tier 0 / protected account: offboard it with the Tier 0 process, not this script."
}
if ($u.DistinguishedName -like "*,$leavers") { throw "$($u.SamAccountName) has already been offboarded ($($u.Description))." }

$groups = @($u.MemberOf | ForEach-Object { (Get-ADGroup -Identity $_).Name } | Sort-Object)
$today = Get-Date -Format yyyy-MM-dd
$note = "Left $today ($Ticket). Groups: $($groups -join ', '). Was in: $(($u.DistinguishedName -split ',', 2)[1])"
$manager = if ($u.Manager) { (Get-ADUser -Identity $u.Manager).SamAccountName } else { $null }
$target = "$($u.SamAccountName)"

if ($PSCmdlet.ShouldProcess($target, "Record groups in info: $($groups -join ', ')")) {
    Set-ADUser -Identity $u -Replace @{ info = $note } -Description "Left $today - $Ticket"
}
if ($PSCmdlet.ShouldProcess($target, 'Disable and set a random unknown password')) {
    Disable-ADAccount -Identity $u
    $bytes = [byte[]]::new(48); [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $random = ConvertTo-SecureString ([Convert]::ToBase64String($bytes) + 'a1!A') -AsPlainText -Force
    Set-ADAccountPassword -Identity $u -Reset -NewPassword $random
}
foreach ($g in $groups) {
    if ($PSCmdlet.ShouldProcess($target, "Remove from $g")) {
        Remove-ADGroupMember -Identity $g -Members $u -Confirm:$false
    }
}
if ($PSCmdlet.ShouldProcess($target, "Move to $leavers")) {
    Move-ADObject -Identity $u.DistinguishedName -TargetPath $leavers
}

[pscustomobject]@{
    SamAccountName = $u.SamAccountName
    RemovedGroups  = $groups
    Manager        = $manager
    MovedTo        = $leavers
    WhatIf         = [bool]$WhatIfPreference
}
