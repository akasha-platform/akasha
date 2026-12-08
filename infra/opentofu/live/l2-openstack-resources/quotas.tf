# Quotas of the project k8s (ADR-0066): a request beyond them fails at once with a quota
# error, before Nova's "No valid host". Nova may place about 10.2 GiB of guest RAM (ADR-0055);
# the thin pool of Cinder holds 114 GiB.
resource "openstack_compute_quotaset_v2" "k8s" {
  project_id = openstack_identity_project_v3.k8s.id
  instances  = 6     # 4 planned, 2 spare for a rebuild
  cores      = 12    # 4 x 2, room for a rebuild
  ram        = 10240 # MiB: the four flavors
}

resource "openstack_blockstorage_quotaset_v3" "k8s" {
  project_id = openstack_identity_project_v3.k8s.id
  volumes    = 10
  snapshots  = 10
  gigabytes  = 100 # below the 114 GiB pool: room for its metadata and snapshots
}

resource "openstack_networking_quota_v2" "k8s" {
  project_id = openstack_identity_project_v3.k8s.id
  floatingip = 4 # the ingress' load balancer, spare
  network    = 2 # k8s-net, spare
  router     = 1
}

resource "openstack_lb_quota_v2" "k8s" {
  project_id   = openstack_identity_project_v3.k8s.id
  loadbalancer = 3
}
