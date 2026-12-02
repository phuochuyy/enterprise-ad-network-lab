# Network printers (issue #39), one per site, in each site's Printers VLAN. There is no physical
# printer in the lab: each "printer" is a small unprivileged LXC container that speaks the raw
# JetDirect protocol on TCP 9100 and keeps every job it receives (role print_device), so a print
# test can check what really arrived. A container costs ~30 MB of RAM where a VM costs ~500.
#
# Only the print server may send jobs to a printer (firewall, docs/print/README.md); printers
# start nothing themselves.
locals {
  print_devices = {
    hq-prn01 = { vm_id = 251, trunk = "vmbr10", vlan = 35, ip = "172.16.35.50", gateway = "172.16.35.1", site = "site-hq", profile = "lab-core" }
    br-prn01 = { vm_id = 252, trunk = "vmbr20", vlan = 135, ip = "172.17.35.50", gateway = "172.17.35.1", site = "site-br", profile = "lab-branch" }
  }
}

# Container template from the Proxmox image index; the SHA-512 is the one that index publishes.
resource "proxmox_download_file" "lxc_debian" {
  node_name          = var.node_name
  datastore_id       = "local"
  content_type       = "vztmpl"
  file_name          = "debian-13-standard_13.6-1_amd64.tar.zst"
  url                = "https://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
  checksum           = "4c0c27ca6ceab5ef0b84db57825a00f26157ef1854bafe97297813e1cbe8ecb8cc9c453cab6b3b0efe1ba193a50c47ece1e41d950e411b8730b835b71e9e754b"
  checksum_algorithm = "sha512"
  overwrite          = false
}

resource "proxmox_virtual_environment_container" "print_device" {
  for_each = local.print_devices

  node_name    = var.node_name
  vm_id        = each.value.vm_id
  description  = "Emulated network printer (raw TCP 9100) - configured by Ansible, role print_device"
  tags         = [each.value.site, each.value.profile, "printer"]
  unprivileged = true

  # systemd 257 (Debian 13) in an unprivileged container needs nesting for its own sandboxing;
  # without it Proxmox warns at every start (the GUI turns it on by default). Set at creation:
  # afterwards only root@pam may change feature flags, and the provider always sends all of them
  # (measured: 403). On an existing container: PUT lxc/<id>/config features=nesting=1.
  features {
    nesting = true
  }

  operating_system {
    template_file_id = proxmox_download_file.lxc_debian.id
    type             = "debian"
  }

  cpu {
    cores = 1
  }

  memory {
    dedicated = 128
    swap      = 0
  }

  disk {
    datastore_id = "local-lvm"
    size         = 2
  }

  network_interface {
    name    = "eth0"
    bridge  = proxmox_network_linux_bridge.site[each.value.trunk].name
    vlan_id = each.value.vlan
  }

  initialization {
    hostname = each.key
    ip_config {
      ipv4 {
        address = "${each.value.ip}/24"
        gateway = each.value.gateway
      }
    }
    dns {
      servers = [each.value.gateway] # the site firewall's resolver: printers resolve nothing internal
    }
    user_account {
      keys = var.lab_ssh_public_key == "" ? [] : [trimspace(var.lab_ssh_public_key)]
    }
  }

  start_on_boot = false # started with the ad-lab profile
  started       = false # at creation only: the RAM profiles start and stop it, not Terraform

  lifecycle {
    ignore_changes = [started] # an apply must not stop a container a profile started
  }
}

output "print_devices" {
  description = "Printer container IDs by name."
  value       = { for k, c in proxmox_virtual_environment_container.print_device : k => c.vm_id }
}
