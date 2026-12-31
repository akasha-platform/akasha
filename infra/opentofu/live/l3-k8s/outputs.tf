output "server_floating_ip" {
  description = "Address of the K3s server from the tailnet."
  value       = openstack_networking_floatingip_v2.server.address
}

output "worker_floating_ips" {
  description = "Addresses of the K3s workers from the tailnet, for the home node's scrapes."
  value       = { for name, fip in openstack_networking_floatingip_v2.worker : name => fip.address }
}

output "nodes" {
  description = "Addresses of the VMs on k8s-net."
  value       = { for name, node in local.nodes : name => node.address }
}
