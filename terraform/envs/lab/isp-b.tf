# Backup Internet line for HQ (#42): a second "ISP" next to vmbr1. It is a Proxmox SDN simple
# zone, so the host's bridge and gateway address come from code, not from hand-edited network
# files. It needs SDN.Allocate on the Terraform role. Its Internet access is the host hook
# scripts/host/lab-isp-b-nat (installed once as root): SDN's own SNAT pins the uplink address.
# 10.10.20.0/24 is unused in both repos (docs/architecture.md, "Addressing").
resource "proxmox_sdn_zone_simple" "isp" {
  id    = "isp"
  nodes = [var.node_name]
}

resource "proxmox_sdn_vnet" "isp_b" {
  id    = "ispb" # also the host bridge's name
  zone  = proxmox_sdn_zone_simple.isp.id
  alias = "Simulated ISP B - HQ backup line"
}

resource "proxmox_sdn_subnet" "isp_b" {
  vnet    = proxmox_sdn_vnet.isp_b.id
  cidr    = "10.10.20.0/24"
  gateway = "10.10.20.1" # the host: ISP B's router
  snat    = false        # the host hook scripts/host/lab-isp-b-nat masquerades (SDN SNAT pins the address)
}

# SDN changes are pending until applied (ifreload on the host). The applier applies when it is
# created, so any change to the zone, vnet or subnet re-creates it (a snat change stayed pending
# without this, measured).
resource "proxmox_sdn_applier" "isp" {
  depends_on = [proxmox_sdn_subnet.isp_b]

  lifecycle {
    replace_triggered_by = [proxmox_sdn_zone_simple.isp, proxmox_sdn_vnet.isp_b, proxmox_sdn_subnet.isp_b]
  }
}
