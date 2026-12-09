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

resource "vault_policy" "runner_agent" {
  name   = "runner-agent"
  policy = <<-EOT
    # The CI agent on the runner (ADR-0070): only creating its jobs' tokens through the two
    # token roles. The Transit signing key of the GitHub App (step 3d-4d) and the AWS
    # certificate (step 3d-4c) are added with their steps.
    path "auth/token/create/${vault_token_auth_backend_role.tofu_pr.role_name}" {
      capabilities = ["update"]
    }
    path "auth/token/create/${vault_token_auth_backend_role.tofu_main.role_name}" {
      capabilities = ["update"]
    }
  EOT
}

# A pull request's plan (ADR-0068): decrypt the L2 state, nothing else, 15 minutes at most.
# Children of the agent's token (revoked with it), without `default`, not renewable, from the
# runner only. With no policies in the request, a token gets exactly allowed_policies.
resource "vault_token_auth_backend_role" "tofu_pr" {
  role_name               = "tofu-pr"
  allowed_policies        = [vault_policy.tofu_l2_state.name]
  token_no_default_policy = true
  orphan                  = false
  renewable               = false
  token_explicit_max_ttl  = 900
  token_bound_cidrs       = [local.runner_cidr]
  token_type              = "service"
}

# The plans, applies and drift plans of main: the L2 state and tofu-l2's OpenStack credential,
# one hour at most.
resource "vault_token_auth_backend_role" "tofu_main" {
  role_name               = "tofu-main"
  allowed_policies        = [vault_policy.tofu_l2_state.name, vault_policy.tofu_l2_openstack_read.name]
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
