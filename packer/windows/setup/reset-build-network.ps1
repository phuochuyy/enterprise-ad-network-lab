# Runs on every CLONE during the sysprep specialize pass (answer/unattend-sysprep.xml.pkrtpl).
# Drops the template's temporary build IP, gateway and DNS so the clone starts on DHCP;
# cloudbase-init then applies the Terraform-defined static address where there is one.
#
# Kept as a file because unattend RunSynchronousCommand/Path is limited to 259 characters - the
# inline one-liner (467 chars) made specialize reject the whole answer file on the first clone.
#
# Writes the TCP/IP interface configuration in the registry directly. In specialize the network
# stack is not up for configuration: Remove-NetIPAddress / Set-NetIPInterface returned without
# error but changed nothing, and netsh answered "Incorrect function." - both found on the first
# DHCP clone (br-cl01), which kept 10.10.10.250 (Manual, DHCP off). The registry values take
# effect on the reboot that ends specialize.
# Never throws: a failure here must not block Setup. The transcript lands next to the Setup logs.
Start-Transcript -Path "$env:SystemRoot\Panther\reset-build-network.log" -Append | Out-Null

$tcpip = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters'
foreach ($k in Get-ChildItem "$tcpip\Interfaces" -ErrorAction SilentlyContinue) {
    $p = Get-ItemProperty $k.PSPath
    if ($p.EnableDHCP -eq 0 -and $p.IPAddress) {
        Write-Output "interface $($k.PSChildName): static $($p.IPAddress -join ',') -> DHCP"
        Set-ItemProperty $k.PSPath -Name EnableDHCP -Value 1 -Type DWord
        foreach ($v in 'IPAddress', 'SubnetMask', 'DefaultGateway', 'DefaultGatewayMetric') {
            Remove-ItemProperty $k.PSPath -Name $v -ErrorAction SilentlyContinue
        }
        Set-ItemProperty $k.PSPath -Name NameServer -Value ''
    }
}
# A default route added with -DefaultGateway can also persist as a PersistentRoutes value.
$routes = "$tcpip\PersistentRoutes"
(Get-Item $routes -ErrorAction SilentlyContinue).Property | Where-Object { $_ -like '0.0.0.0,0.0.0.0,*' } |
    ForEach-Object { Write-Output "persistent default route $_ removed"; Remove-ItemProperty $routes -Name $_ }

Stop-Transcript | Out-Null
exit 0
