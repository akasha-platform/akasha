# Runner (ADR-0068, ADR-0069): the CI agent, which polls GitHub and runs `tofu` for L2 and L3
# in a sandbox. On br-mgmt only; routed, resolved and timed by the router (Ansible role
# lab_client). Apart from the bastion and its Kolla and Ansible keys. Its 512 MiB swap file is
# made by Ansible (role vm_swap, host_vars/runner.yml).
module "runner" {
  source = "../../modules/libvirt-vm"

  name             = "runner"
  memory_mib       = 512 # ADR-0069
  vcpus            = 1
  cpu_set          = "16-27" # E-cores of insa
  disk_gib         = 20
  pool             = libvirt_pool.akasha.name
  base_volume_path = libvirt_volume.debian13.path
  qemu_uid         = local.qemu_uid
  qemu_gid         = local.qemu_gid

  interfaces = [{
    bridge = "br-mgmt"
    mac    = "52:54:00:0a:00:0d"
    filter = { name = "clean-traffic", ips = ["10.10.0.13"] } # ADR-0073
  }]

  user_data = templatefile("${path.module}/templates/user-data.yaml.tftpl", {
    hostname = "runner"
    ssh_key  = trimspace(var.ssh_public_key)
  })

  network_config = templatefile("${path.module}/templates/vm-network.yaml.tftpl", {
    mac     = "52:54:00:0a:00:0d"
    address = "10.10.0.13/24"
  })
}
