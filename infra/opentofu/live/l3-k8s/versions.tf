# L3: the VMs of the K3s cluster in the project k8s (ADR-0010, ADR-0074), applied by the owner
# from the laptop until the CI agent does (P4 step 4h). See docs/runbooks/opentofu-l3.md.
terraform {
  required_version = "~> 1.13.9" # >= 1.13.9 and < 1.14 (state-persistence fix, ADR-0031)

  required_providers {
    openstack = {
      source  = "terraform-provider-openstack/openstack"
      version = "3.5.1" # pinned exactly (ADR-0007), as in L2
    }
  }
}
