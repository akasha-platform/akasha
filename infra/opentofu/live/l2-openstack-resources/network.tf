# Networks (ADR-0066, ADR-0054). `ext` is the lab's external network: flat on physnet1 (the
# nodes' `ext` NIC, br-ext on insa), the lab's router as gateway, floating IPs from .100 to
# .250, no DHCP; it belongs to the admin project. External, not shared: every project may use
# it for a router's gateway and floating IPs, none may plug a VM into it. The project's network
# sits behind a router with SNAT. Security groups belong to the VMs (L3, P4).
resource "openstack_networking_network_v2" "ext" {
  name     = "ext"
  external = true
  shared   = false

  segments {
    network_type     = "flat"
    physical_network = "physnet1"
  }
}

resource "openstack_networking_subnet_v2" "ext" {
  name        = "ext-subnet"
  network_id  = openstack_networking_network_v2.ext.id
  cidr        = "10.20.0.0/24"
  gateway_ip  = "10.20.0.1"
  enable_dhcp = false

  allocation_pool {
    start = "10.20.0.100"
    end   = "10.20.0.250"
  }
}

resource "openstack_networking_network_v2" "k8s" {
  name        = "k8s-net"
  description = "The K3s cluster's network, behind k8s-router (ADR-0066)"
  tenant_id   = openstack_identity_project_v3.k8s.id
}

resource "openstack_networking_subnet_v2" "k8s" {
  name            = "k8s-subnet"
  network_id      = openstack_networking_network_v2.k8s.id
  tenant_id       = openstack_identity_project_v3.k8s.id
  cidr            = "192.168.10.0/24"
  dns_nameservers = ["10.20.0.1"]
}

resource "openstack_networking_router_v2" "k8s" {
  name                = "k8s-router"
  description         = "SNAT from k8s-net to the lab's ext network (ADR-0066)"
  tenant_id           = openstack_identity_project_v3.k8s.id
  external_network_id = openstack_networking_network_v2.ext.id
  enable_snat         = true
}

resource "openstack_networking_router_interface_v2" "k8s" {
  router_id = openstack_networking_router_v2.k8s.id
  subnet_id = openstack_networking_subnet_v2.k8s.id
}
