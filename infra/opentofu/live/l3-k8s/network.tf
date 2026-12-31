# The VMs' addresses and their security groups (ADR-0074). The network, its subnet and its router
# belong to L2, which creates them as admin for the project k8s.
data "openstack_networking_network_v2" "k8s" {
  name = "k8s-net"
}

data "openstack_networking_subnet_v2" "k8s" {
  name       = "k8s-subnet"
  network_id = data.openstack_networking_network_v2.k8s.id
}

locals {
  # The tailnet as the VMs see it: insa masquerades it to its transit address (ADR-0008), and
  # the tailnet's policy lets only the owner's laptop reach 10.20.0.0/24.
  tailnet_source = "10.255.255.1/32"

  # Who may open what, by security group: `node` is on the three VMs, `server` and `worker` on
  # theirs. Only the ports K3s documents for one server and Flannel VXLAN, and SSH:
  # https://docs.k3s.io/installation/requirements#inbound-rules-for-k3s-nodes
  # and, on the workers, Kubernetes' NodePort range for the load balancers (ADR-0076). OVN's load
  # balancer keeps the client's address, and checks the workers from an address of its own in k8s-net.
  # Neutron adds to each group the rules that let all outgoing traffic through.
  rules = {
    node_flannel      = { group = "node", protocol = "udp", port = 8472, from_group = "node", description = "Flannel VXLAN, the pods' network between nodes" }
    node_kubelet      = { group = "node", protocol = "tcp", port = 10250, from_group = "node", description = "kubelet: logs, exec, metrics" }
    server_api_nodes  = { group = "server", protocol = "tcp", port = 6443, from_group = "node", description = "The Kubernetes API, from the nodes" }
    server_api_laptop = { group = "server", protocol = "tcp", port = 6443, from_cidr = local.tailnet_source, description = "The Kubernetes API, from the owner's laptop" }
    server_ssh        = { group = "server", protocol = "tcp", port = 22, from_cidr = local.tailnet_source, description = "SSH, from the owner's laptop" }
    worker_ssh        = { group = "worker", protocol = "tcp", port = 22, from_group = "server", description = "SSH through the server (ProxyJump)" }
    worker_lb_laptop  = { group = "worker", protocol = "tcp", port = 30000, port_max = 32767, from_cidr = local.tailnet_source, description = "Load balancers, from the owner's laptop" }
    worker_lb_checks  = { group = "worker", protocol = "tcp", port = 30000, port_max = 32767, from_cidr = data.openstack_networking_subnet_v2.k8s.cidr, description = "Load balancers' health checks by OVN" }
    node_metrics      = { group = "node", protocol = "tcp", port = 9100, from_cidr = local.tailnet_source, description = "node exporter, from the home node (ADR-0079)" }
  }
}

resource "openstack_networking_secgroup_v2" "k3s" {
  for_each = {
    node   = "Every node of the K3s cluster (ADR-0074)"
    server = "The K3s server (ADR-0074)"
    worker = "The K3s workers (ADR-0074)"
  }
  name        = "k3s-${each.key}"
  description = each.value
}

resource "openstack_networking_secgroup_rule_v2" "k3s" {
  for_each          = local.rules
  security_group_id = openstack_networking_secgroup_v2.k3s[each.value.group].id
  description       = each.value.description
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = each.value.protocol
  port_range_min    = each.value.port
  port_range_max    = try(each.value.port_max, each.value.port)
  remote_ip_prefix  = try(each.value.from_cidr, null)
  remote_group_id   = try(openstack_networking_secgroup_v2.k3s[each.value.from_group].id, null)
}

# A port of its own per VM: a VM created again keeps its address.
resource "openstack_networking_port_v2" "node" {
  for_each       = local.nodes
  name           = each.key
  network_id     = data.openstack_networking_network_v2.k8s.id
  admin_state_up = true
  security_group_ids = [
    openstack_networking_secgroup_v2.k3s["node"].id,
    openstack_networking_secgroup_v2.k3s[each.value.role].id,
  ]

  fixed_ip {
    subnet_id  = data.openstack_networking_subnet_v2.k8s.id
    ip_address = each.value.address
  }
}

# The ways in from outside k8s-net. Neutron picks the addresses in 10.20.0.100-250: choosing them
# takes a role that tofu-l3 does not have.
resource "openstack_networking_floatingip_v2" "server" {
  pool        = "ext"
  port_id     = openstack_networking_port_v2.node["k3s-server-1"].id
  description = "The K3s server: SSH and the Kubernetes API from the tailnet (ADR-0074)"
}

# The workers' only use of theirs: the home node scrapes their node exporter (ADR-0079). Their
# security group still accepts SSH from the server only.
resource "openstack_networking_floatingip_v2" "worker" {
  for_each    = { for name, node in local.nodes : name => node if node.role == "worker" }
  pool        = "ext"
  port_id     = openstack_networking_port_v2.node[each.key].id
  description = "A K3s worker: its node exporter from the home node (ADR-0079)"
}
