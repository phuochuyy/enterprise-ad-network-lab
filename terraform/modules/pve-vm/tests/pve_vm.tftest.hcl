# Unit tests: `terraform test` from terraform/modules/pve-vm. No Proxmox needed (mock provider).

mock_provider "proxmox" {}

variables {
  name            = "hq-dc01"
  vm_id           = 201
  network_devices = [{ bridge = "vmbr10", vlan_id = 20 }]
}

run "windows_clone_defaults" {
  command = plan

  variables {
    template_vm_id = 9002
    os_type        = "win11"
    tags           = ["site-hq", "lab-core"]
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.clone[0].vm_id == 9002 && proxmox_virtual_environment_vm.this.clone[0].full
    error_message = "Must full-clone the requested template."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.cdrom) == 0
    error_message = "No CD-ROM expected when cloning."
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.efi_disk[0].pre_enrolled_keys
    error_message = "Windows on OVMF must have Secure Boot keys pre-enrolled."
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.tags == tolist(["lab-core", "site-hq", "terraform"])
    error_message = "Tags must be sorted, de-duplicated and include 'terraform'."
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.network_device[0].vlan_id == 20 && proxmox_virtual_environment_vm.this.network_device[0].model == "virtio"
    error_message = "NIC must be virtio on VLAN 20."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.initialization) == 0
    error_message = "Windows clones must not get a cloud-init drive."
  }
}

run "opnsense_from_iso" {
  command = plan

  variables {
    name        = "hq-fw01"
    vm_id       = 101
    iso_file_id = "local:iso/opnsense.iso"
    os_type     = "other"
    bios        = "seabios"
    network_devices = [
      { bridge = "vmbr1" },
      { bridge = "vmbr10" },
    ]
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.cdrom[0].file_id == "local:iso/opnsense.iso"
    error_message = "Installer ISO must be attached."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.clone) == 0 && length(proxmox_virtual_environment_vm.this.efi_disk) == 0
    error_message = "ISO install on SeaBIOS: no clone, no EFI disk."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.network_device) == 2 && proxmox_virtual_environment_vm.this.network_device[0].vlan_id == null
    error_message = "Firewall needs untagged WAN + trunk LAN."
  }
}

run "linux_cloud_init_dhcp_drops_gateway" {
  command = plan

  variables {
    name           = "hq-lnx01"
    vm_id          = 221
    template_vm_id = 9004
    cloud_init = {
      ipv4_cidr = "dhcp"
      gateway   = "172.16.20.1"
    }
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.initialization[0].ip_config[0].ipv4[0].gateway == null
    error_message = "Gateway must be omitted when using DHCP."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.initialization[0].dns) == 0
    error_message = "No dns block without DNS settings (Proxmox does not store an empty one: perpetual diff)."
  }
}

run "static_cloud_init_sets_dns" {
  command = plan

  variables {
    name           = "hq-lnx01"
    vm_id          = 221
    template_vm_id = 9004
    cloud_init = {
      ipv4_cidr   = "172.16.20.61/24"
      gateway     = "172.16.20.1"
      dns_servers = ["172.16.20.11", "172.17.20.11"]
      dns_domain  = "corp.huylab.internal"
    }
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.initialization[0].dns[0].servers == tolist(["172.16.20.11", "172.17.20.11"])
    error_message = "DNS servers must be passed to cloud-init."
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.initialization[0].dns[0].domain == "corp.huylab.internal"
    error_message = "DNS search domain must be passed to cloud-init."
  }
}

run "windows11_gets_tpm" {
  command = plan

  variables {
    name           = "br-cl01"
    vm_id          = 231
    template_vm_id = 9003
    os_type        = "win11"
    tpm            = true
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.tpm_state[0].version == "v2.0"
    error_message = "Windows 11 requires TPM 2.0."
  }
}

run "rejects_bad_hostname" {
  command = plan

  variables {
    name = "DC01"
  }

  expect_failures = [var.name]
}

run "rejects_bad_disk_interface" {
  command = plan

  variables {
    disks = [{ interface = "hda", size_gb = 10 }]
  }

  expect_failures = [var.disks]
}

run "windows_configdrive2_without_user" {
  command = plan

  variables {
    template_vm_id = 9001
    os_type        = "win11"
    cloud_init = {
      type        = "configdrive2"
      ipv4_cidr   = "172.16.20.11/24"
      gateway     = "172.16.20.1"
      dns_servers = ["172.16.20.11"]
    }
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.initialization[0].type == "configdrive2"
    error_message = "Windows clones need a configdrive2 cloud-init drive for cloudbase-init."
  }

  assert {
    condition     = length(proxmox_virtual_environment_vm.this.initialization[0].user_account) == 0
    error_message = "No cloud-init user for Windows (password is baked into the template)."
  }
}

run "rejects_unknown_cloud_init_type" {
  command = plan

  variables {
    cloud_init = { type = "nocloudx", ipv4_cidr = "dhcp" }
  }

  expect_failures = [var.cloud_init]
}

run "fixed_mac_address_for_dhcp_reservation" {
  command = plan

  variables {
    network_devices = [{ bridge = "vmbr20", vlan_id = 130, mac_address = "BC:24:11:00:02:31" }]
  }

  assert {
    condition     = proxmox_virtual_environment_vm.this.network_device[0].mac_address == "BC:24:11:00:02:31"
    error_message = "A fixed MAC must reach the VM, or the DHCP reservation would not match."
  }
}

run "rejects_lower_case_mac_address" {
  command = plan

  variables {
    network_devices = [{ bridge = "vmbr20", mac_address = "bc:24:11:00:02:31" }]
  }

  expect_failures = [var.network_devices]
}
