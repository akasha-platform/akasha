# The cluster's base image: the same pinned Debian 13 genericcloud build as the lab's VMs
# (infra/opentofu/live/l0-host/images.json, ADR-0033), fetched and checked on the laptop by
# scripts/fetch_image.py, uploaded from that file. It belongs to the admin project and is
# shared with k8s. A new build is a new image, never a change in place.
locals {
  images   = jsondecode(file("${path.module}/../l0-host/images.json"))
  debian13 = pathexpand("~/.cache/akasha/images/${local.images.debian13.file}")
}

resource "openstack_images_image_v2" "debian13" {
  name             = trimsuffix(local.images.debian13.file, ".qcow2")
  local_file_path  = local.debian13
  container_format = "bare"
  disk_format      = "qcow2"
  visibility       = "shared"

  properties = {
    os_distro  = "debian"
    os_version = "13"
  }

  lifecycle {
    # Uploaded once, the local copy may be gone later; the cache path is the provider's, local to
    # the machine that runs tofu ($HOME/.terraform/image_cache: the laptop's, or the CI job's).
    ignore_changes = [local_file_path, image_cache_path]

    precondition {
      condition     = !fileexists(local.debian13) || filesha512(local.debian13) == local.images.debian13.sha512
      error_message = "The cached Debian image does not match images.json: delete it and run scripts/fetch_image.py debian13."
    }
  }
}

resource "openstack_images_image_access_v2" "debian13_k8s" {
  image_id  = openstack_images_image_v2.debian13.id
  member_id = openstack_identity_project_v3.k8s.id
  status    = "accepted" # the admin accepts for k8s, so that the image shows in its list
}
