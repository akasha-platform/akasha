# The OpenStack APIs through their public endpoints (ADR-0053), as the user `tofu-l3` (role
# member on the project k8s, ADR-0066) with its application credential, which comes from OpenBao
# (kv/openstack/tofu-l3) for the session only, as OS_APPLICATION_CREDENTIAL_ID and
# OS_APPLICATION_CREDENTIAL_SECRET.
provider "openstack" {
  auth_url      = "https://api.akasha.internal:5000/v3"
  region        = "RegionOne"
  endpoint_type = "public"
  cacert_file   = "${path.module}/../../../pki/akasha-root-ca.crt"
}
