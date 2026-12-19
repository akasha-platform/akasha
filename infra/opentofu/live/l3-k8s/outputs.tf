output "server_floating_ip" {
  description = "Address of the K3s server from the tailnet."
  value       = openstack_networking_floatingip_v2.server.address
}

output "nodes" {
  description = "Addresses of the VMs on k8s-net."
  value       = { for name, node in local.nodes : name => node.address }
}
