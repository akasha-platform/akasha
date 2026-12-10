# What P4 (the L3 stack) looks up by name; IDs only, nothing secret.
output "project_k8s_id" {
  value = openstack_identity_project_v3.k8s.id
}

output "network_k8s_id" {
  value = openstack_networking_network_v2.k8s.id
}

output "network_ext_id" {
  value = openstack_networking_network_v2.ext.id
}

output "image_debian13_id" {
  value = data.openstack_images_image_v2.debian13.id
}
