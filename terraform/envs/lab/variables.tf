variable "pve_endpoint" {
  description = "Proxmox API endpoint."
  type        = string
  default     = "https://127.0.0.1:8006/"
}

variable "pve_insecure" {
  description = "Skip TLS verification. True only because the lab talks to the host's self-signed cert over loopback."
  type        = bool
  default     = true
}

variable "node_name" {
  description = "Proxmox node name."
  type        = string
  default     = "pve"
}

variable "opnsense_template_vm_id" {
  description = "VMID of the Packer OPNsense template (packer/opnsense)."
  type        = number
  default     = 9005
}

variable "lab_ssh_public_key" {
  description = "Lab automation public key for cloud-init users; scripts/tf.sh reads ~/.config/lab/id_ed25519.pub."
  type        = string
  default     = ""
}

variable "ws2022_core_template_vm_id" {
  description = "VMID of the Packer Windows Server 2022 Core template (packer/windows)."
  type        = number
  default     = 9001
}

variable "ad_domain" {
  description = "AD DS forest root domain (ADR-0003)."
  type        = string
  default     = "corp.huylab.internal"
}

variable "win11_template_vm_id" {
  description = "VMID of the Packer Windows 11 template (packer/windows)."
  type        = number
  default     = 9003
}

variable "ubuntu_template_vm_id" {
  description = "VMID of the Packer Ubuntu 24.04 template (packer/ubuntu)."
  type        = number
  default     = 9004
}
