# The CI agent's identity on the VM runner (ADR-0068, ADR-0070): an AppRole whose secret ID and
# tokens work from the runner's address only, and two token roles through which the agent gives
# each job a short, narrower token. The secret ID is created on the laptop, wrapped, and
# unwrapped on the runner (runbook runner.md).
locals {
  runner_cidr = "10.10.0.13/32"
}

resource "vault_policy" "tofu_l2_openstack_read" {
  name   = "tofu-l2-openstack-read"
  policy = <<-EOT
    # The OpenStack application credential of tofu-l2 (ADR-0067): read only, for the plans,
    # applies and drift plans of main (token role tofu-main, ADR-0070).
    path "${vault_mount.kv.path}/data/openstack/tofu-l2" {
      capabilities = ["read"]
    }
  EOT
}

# A job's token revokes itself when its job ends (B26, ADR-0070 Updates): the job tokens have no
# `default` policy, which holds this path among others.
resource "vault_policy" "token_revoke_self" {
  name   = "token-revoke-self"
  policy = <<-EOT
    path "auth/token/revoke-self" {
      capabilities = ["update"]
    }
  EOT
}

resource "vault_policy" "runner_agent" {
  name   = "runner-agent"
  policy = <<-EOT
    # The CI agent on the runner (ADR-0070): creating its jobs' tokens through the two token
    # roles, having its AWS certificate signed from a CSR (its key never leaves the runner),
    # and signing the GitHub App's JWT with the App's key in Transit (ADR-0068): sign only; the
    # key, imported by the owner, is neither readable nor exportable.
    path "auth/token/create/${vault_token_auth_backend_role.tofu_pr.role_name}" {
      capabilities = ["update"]
    }
    path "auth/token/create/${vault_token_auth_backend_role.tofu_main.role_name}" {
      capabilities = ["update"]
    }
    path "${vault_mount.pki.path}/sign/aws-runner" {
      capabilities = ["update"]
    }
    path "${vault_mount.transit.path}/sign/github-app" {
      capabilities = ["update"]
    }
  EOT

  depends_on = [vault_generic_endpoint.role_aws_runner]
}

# The runner's client certificate for IAM Roles Anywhere (ADR-0070): the single name
# `akasha-runner-aws`, outside akasha.internal so that the role `server` cannot issue it. Client
# use only, EC P-256, one day at most, not stored (AWS checks no CRL; the certificate expires
# instead). Signed from the runner's CSR. `not_after_bound = forbid`: a caller cannot choose
# its own expiry (the default `permit` would let it bypass max_ttl and get a certificate for
# years). The renewal asks for no SAN (`exclude_cn_from_sans`, a parameter of each request, not
# of the role), so that the certificate stays within the root's name constraints (ADR-0044).
resource "vault_generic_endpoint" "role_aws_runner" {
  path                 = "${vault_mount.pki.path}/roles/aws-runner"
  ignore_absent_fields = true
  data_json = jsonencode({
    allowed_domains             = ["akasha-runner-aws"]
    allow_bare_domains          = true
    allow_subdomains            = false
    allow_glob_domains          = false
    allow_wildcard_certificates = false
    allow_localhost             = false
    allow_any_name              = false
    enforce_hostnames           = true
    allow_ip_sans               = false
    allowed_uri_sans            = []
    use_csr_common_name         = true
    use_csr_sans                = false
    require_cn                  = true
    server_flag                 = false
    client_flag                 = true
    key_type                    = "ec"
    key_bits                    = 256
    key_usage                   = ["DigitalSignature"]
    ttl                         = 86400 # one day
    max_ttl                     = 86400
    no_store                    = true
    not_after_bound             = "forbid"
  })
}

# A pull request's plan (ADR-0068): decrypt the L2 state and revoke itself, nothing else, 15
# minutes at most.
# Children of the agent's token (revoked with it), without `default`, not renewable, from the
# runner only. With no policies in the request, a token gets exactly allowed_policies.
resource "vault_token_auth_backend_role" "tofu_pr" {
  role_name               = "tofu-pr"
  allowed_policies        = [vault_policy.tofu_l2_state.name, vault_policy.token_revoke_self.name]
  token_no_default_policy = true
  orphan                  = false
  renewable               = false
  token_explicit_max_ttl  = 900
  token_bound_cidrs       = [local.runner_cidr]
  token_type              = "service"
}

# The plans, applies and drift plans of main: the L2 state and tofu-l2's OpenStack credential,
# revoke itself, one hour at most.
resource "vault_token_auth_backend_role" "tofu_main" {
  role_name = "tofu-main"
  allowed_policies = [
    vault_policy.tofu_l2_state.name, vault_policy.tofu_l2_openstack_read.name, vault_policy.token_revoke_self.name,
  ]
  token_no_default_policy = true
  orphan                  = false
  renewable               = false
  token_explicit_max_ttl  = 3600
  token_bound_cidrs       = [local.runner_cidr]
  token_type              = "service"
}

# The agent's own login. Its token keeps `default` (lookup, renew and revoke itself), lasts one
# hour, is renewed up to a day, then the agent logs in again. The secret ID never expires and
# has no use limit: it survives a long shutdown of the lab (ADR-0070).
resource "vault_approle_auth_backend_role" "runner" {
  backend               = vault_auth_backend.approle.path
  role_name             = "runner"
  token_policies        = [vault_policy.runner_agent.name]
  token_ttl             = 3600
  token_max_ttl         = 86400
  token_bound_cidrs     = [local.runner_cidr]
  secret_id_bound_cidrs = [local.runner_cidr]
  secret_id_ttl         = 0
  secret_id_num_uses    = 0
  token_type            = "service"
}
