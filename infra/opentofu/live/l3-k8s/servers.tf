# The cluster's VMs (ADR-0010, ADR-0074): one K3s server, two workers. The flavors come from L2
# (ADR-0066) and give the root disk, local to the compute.
locals {
  nodes = {
    "k3s-server-1" = { role = "server", address = "192.168.10.11" }
    "k3s-worker-1" = { role = "worker", address = "192.168.10.21" }
    "k3s-worker-2" = { role = "worker", address = "192.168.10.22" }
  }
  images = jsondecode(file("${path.module}/../l0-host/images.json"))
}

# The Debian image of L2 (ADR-0072), shared with k8s.
data "openstack_images_image_v2" "debian13" {
  name = trimsuffix(local.images.debian13.file, ".qcow2")

  lifecycle {
    postcondition {
      condition     = lookup(self.properties, "os_hash_value", "") == local.images.debian13.sha512
      error_message = "The Debian image in Glance does not match images.json (runbook opentofu-l2.md)."
    }
  }
}

# The key's comment is dropped: plans may be published.
resource "openstack_compute_keypair_v2" "owner" {
  name       = "k3s-owner"
  public_key = join(" ", slice(split(" ", trimspace(var.ssh_public_key)), 0, 2))
}

# Hard anti-affinity: Nova refuses to put both workers on one compute, so that losing a compute
# leaves a worker. Both would not fit in one anyway (ADR-0055).
resource "openstack_compute_servergroup_v2" "workers" {
  name     = "k3s-workers"
  policies = ["anti-affinity"]
}

# No user data: pods can read it through the metadata service (ADR-0074). cloud-init sets the
# hostname and the key of the user debian; Ansible does the rest (step 4d).
resource "openstack_compute_instance_v2" "node" {
  for_each     = local.nodes
  name         = each.key
  image_id     = data.openstack_images_image_v2.debian13.id
  flavor_name  = "k3s.${each.value.role}"
  key_pair     = openstack_compute_keypair_v2.owner.name
  config_drive = false # Nova cannot block-migrate an instance that has one (ADR-0074)

  network {
    port = openstack_networking_port_v2.node[each.key].id
  }

  dynamic "scheduler_hints" {
    for_each = each.value.role == "worker" ? [openstack_compute_servergroup_v2.workers.id] : []
    content {
      group = scheduler_hints.value
    }
  }

  lifecycle {
    # The provider answers a new image with a Nova rebuild, shown as a change in place: it wipes
    # the root disks of the whole cluster at once. A VM takes a new image only when it is
    # replaced on purpose, one at a time (runbook opentofu-l3.md).
    ignore_changes = [image_id]
  }
}
