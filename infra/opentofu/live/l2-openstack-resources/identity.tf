# Who uses the cloud for the Kubernetes cluster (ADR-0066, ADR-0067). The domain and the
# project hold everything of P4; the users have no password here: the owner sets the daily
# user's once from the bastion, and the service users get an application credential in P4
# (Keystone lets a user create only its own; script as infra/scripts/tofu_l2_credential.py).
resource "openstack_identity_project_v3" "domain" {
  name        = "akasha"
  is_domain   = true
  description = "The lab's Kubernetes platform (ADR-0066)"

  lifecycle {
    prevent_destroy = true
  }
}

resource "openstack_identity_project_v3" "k8s" {
  name        = "k8s"
  domain_id   = openstack_identity_project_v3.domain.id
  description = "The K3s cluster: its VMs, network, volumes and load balancers (ADR-0066)"

  lifecycle {
    prevent_destroy = true
  }
}

data "openstack_identity_role_v3" "role" {
  for_each = toset(["member", "load-balancer_member"])
  name     = each.key
}

locals {
  # The least roles each user's work needs on the project k8s. Octavia asks for
  # load-balancer_member to read and write load balancers; with oslo.policy's new defaults it
  # asks for member as well.
  users = {
    dhuy21 = {
      description = "The owner, day to day (Horizon); the password is set from the bastion"
      roles       = ["member", "load-balancer_member"]
    }
    k3s-cloud = {
      description = "The cluster's cloud provider and Cinder CSI driver (P4)"
      roles       = ["member", "load-balancer_member"]
    }
    tofu-l3 = {
      description = "OpenTofu, the L3 stack: the cluster's VMs (P4)"
      roles       = ["member"]
    }
  }
  assignments = merge([
    for user, spec in local.users : { for role in spec.roles : "${user}/${role}" => { user = user, role = role } }
  ]...)
}

resource "openstack_identity_user_v3" "user" {
  for_each           = local.users
  name               = each.key
  domain_id          = openstack_identity_project_v3.domain.id
  default_project_id = openstack_identity_project_v3.k8s.id
  description        = each.value.description
}

resource "openstack_identity_role_assignment_v3" "k8s" {
  for_each   = local.assignments
  project_id = openstack_identity_project_v3.k8s.id
  user_id    = openstack_identity_user_v3.user[each.value.user].id
  role_id    = data.openstack_identity_role_v3.role[each.value.role].id
}
