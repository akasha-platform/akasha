# The cluster's base image: the same pinned Debian 13 genericcloud build as the lab's VMs
# (infra/opentofu/live/l0-host/images.json, ADR-0033). It is uploaded apart from this stack, from
# the laptop, by scripts/fetch_image.py --upload, which checks the file against the pin first;
# this stack only looks it up and shares it with k8s (ADR-0072). A new build is a new image,
# never a change in place.
locals {
  images = jsondecode(file("${path.module}/../l0-host/images.json"))
}

data "openstack_images_image_v2" "debian13" {
  name = trimsuffix(local.images.debian13.file, ".qcow2")

  lifecycle {
    # Glance computes the image's SHA-512 at upload; the provider returns it among the
    # properties (gophercloud keeps unknown fields there). Two images of that name fail the read.
    postcondition {
      condition     = lookup(self.properties, "os_hash_value", "") == local.images.debian13.sha512 && self.size_bytes == local.images.debian13.size
      error_message = "The Debian image in Glance does not match images.json: run scripts/fetch_image.py debian13 --upload."
    }
  }
}

# The image was a resource of this stack until ADR-0072: forget it without deleting it.
removed {
  from = openstack_images_image_v2.debian13

  lifecycle {
    destroy = false
  }
}

resource "openstack_images_image_access_v2" "debian13_k8s" {
  image_id  = data.openstack_images_image_v2.debian13.id
  member_id = openstack_identity_project_v3.k8s.id
  status    = "accepted" # the admin accepts for k8s, so that the image shows in its list
}
