# Windows 11 clients, cloned from tpl-win11-ent (9003). Addresses come from DHCP (the DC
# failover pair); the fixed MAC matches the DHCP reservation in ansible/inventory/lab.yml, so the
# client has a known address from its first boot. Joined and configured by Ansible.
locals {
  workstations = {
    br-cl01 = {
      vm_id     = 231, trunk = "vmbr20", vlan = 130, mac = "BC:24:11:00:02:31",
      memory_mb = 3072, memory_min_mb = 2048, site = "site-br", profile = "lab-branch"
    }
  }
}

module "workstation" {
  source   = "../../modules/pve-vm"
  for_each = local.workstations

  name           = each.key
  vm_id          = each.value.vm_id
  description    = "Windows 11 client ${var.ad_domain} - configured by Ansible"
  template_vm_id = var.win11_template_vm_id
  os_type        = "win11"
  tpm            = true
  cpu_cores      = 2
  memory_mb      = each.value.memory_mb
  memory_min_mb  = each.value.memory_min_mb # ballooning floor (ADR-0006)
  disks          = [{ interface = "scsi0", size_gb = 64 }]
  tags           = [each.value.site, each.value.profile, "workstation"]

  network_devices = [{
    bridge      = proxmox_network_linux_bridge.site[each.value.trunk].name
    vlan_id     = each.value.vlan
    mac_address = each.value.mac
  }]

  cloud_init = {
    type      = "configdrive2"
    ipv4_cidr = "dhcp" # reservation on the DCs; DNS and router from DHCP
  }

  on_boot       = false # clients are started when needed (RAM)
  startup_order = 4
  depends_on    = [module.domain_controller]
}

output "workstations" {
  description = "Workstation VMIDs by name."
  value       = { for k, m in module.workstation : k => m.vm_id }
}
