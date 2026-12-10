# Flavors private to k8s (ADR-0066): one server, two workers and one CI node take 10 240 MiB,
# the project's RAM quota. P4 measures and resizes them if needed (open question B1).
# Test of the CI agent's plan (step 3d-5e, second try); this pull request is never merged.
locals {
  flavors = {
    "k3s.server" = { vcpus = 2, ram = 2048, disk = 20 }
    "k3s.worker" = { vcpus = 2, ram = 3072, disk = 20 }
    "k3s.ci"     = { vcpus = 2, ram = 2048, disk = 30 }
  }
}

resource "openstack_compute_flavor_v2" "k3s" {
  for_each  = local.flavors
  name      = each.key
  vcpus     = each.value.vcpus
  ram       = each.value.ram
  disk      = each.value.disk
  is_public = false
}

resource "openstack_compute_flavor_access_v2" "k3s" {
  for_each  = local.flavors
  flavor_id = openstack_compute_flavor_v2.k3s[each.key].id
  tenant_id = openstack_identity_project_v3.k8s.id
}
