# Linux member servers, cloned from tpl-ubuntu-2404 (9004) and joined to the domain with
# realmd/sssd by Ansible (playbooks/linux.yml, issue #10). Unlike the Windows members they get
# the DCs as resolvers from the start: cloud-init configures netplan before the first boot and
# there is no promotion to wait for.
locals {
  linux_servers = {
    hq-lnx01 = {
      vm_id     = 221, trunk = "vmbr10", vlan = 20, ip = "172.16.20.61", gateway = "172.16.20.1",
      memory_mb = 1024, memory_min_mb = 512, site = "site-hq", profile = "lab-core", role = "linux"
    }
  }
}

module "linux_server" {
  source   = "../../modules/pve-vm"
  for_each = local.linux_servers

  name           = each.key
  vm_id          = each.value.vm_id
  description    = "Linux member server ${var.ad_domain} - configured by Ansible"
  template_vm_id = var.ubuntu_template_vm_id
  os_type        = "l26"
  bios           = "seabios"
  cpu_cores      = 1
  memory_mb      = each.value.memory_mb
  memory_min_mb  = each.value.memory_min_mb # ballooning floor (ADR-0006)
  disks          = [{ interface = "scsi0", size_gb = 16 }]
  tags           = [each.value.site, each.value.profile, each.value.role]

  network_devices = [{ bridge = proxmox_network_linux_bridge.site[each.value.trunk].name, vlan_id = each.value.vlan }]

  cloud_init = {
    type        = "nocloud"
    ipv4_cidr   = "${each.value.ip}/24"
    gateway     = each.value.gateway
    dns_servers = ["172.16.20.11", "172.17.20.11"] # hq-dc01 (same site) first, then br-dc01
    dns_domain  = var.ad_domain
    username    = "ansible"
    ssh_keys    = var.lab_ssh_public_key == "" ? [] : [trimspace(var.lab_ssh_public_key)]
  }

  on_boot       = true
  startup_order = 3 # after firewalls and DCs
  depends_on    = [module.domain_controller]
}

output "linux_servers" {
  description = "Linux server VMIDs by name."
  value       = { for k, m in module.linux_server : k => m.vm_id }
}
