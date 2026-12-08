# L2: the OpenStack resources the Kubernetes cluster runs in (ADR-0066), applied by the owner
# from the laptop until CI applies it (ADR-0032 Updates, ADR-0067). See
# docs/runbooks/opentofu-l2.md.
terraform {
  required_version = "~> 1.13.9" # >= 1.13.9 and < 1.14 (state-persistence fix, ADR-0031)

  required_providers {
    openstack = {
      source  = "terraform-provider-openstack/openstack"
      version = "3.5.1" # pinned exactly (ADR-0007); released 2026-12-01, past the cooldown
    }
  }
}
