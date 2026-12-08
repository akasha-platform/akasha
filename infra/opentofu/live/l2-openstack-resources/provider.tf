# The OpenStack APIs through their public endpoints on the external VIP (ADR-0053), as the
# user `tofu-l2` (role admin on the project admin, ADR-0067) with its application credential.
# The credential comes from OpenBao (kv/openstack/tofu-l2) for the session only, as
# OS_APPLICATION_CREDENTIAL_ID and OS_APPLICATION_CREDENTIAL_SECRET; the laptop resolves
# api.akasha.internal through its /etc/hosts line (runbook opentofu-l2.md).
provider "openstack" {
  auth_url      = "https://api.akasha.internal:5000/v3"
  region        = "RegionOne"
  endpoint_type = "public"
  cacert_file   = "${path.module}/../../../pki/akasha-root-ca.crt"
}
