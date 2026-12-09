# Client-side encryption of the state and of plan files with OpenBao Transit (ADR-0032,
# ADR-0067): every write asks for a new data key wrapped by the key `tofu-l2`. OpenBao's address
# comes from BAO_ADDR: the SSH tunnel to its loopback listener on the laptop
# (http://127.0.0.1:8200, runbook opentofu-l2.md), its TLS listener on the runner (the CI agent,
# ADR-0071). The token is a child token with the policy `tofu-l2-state` only, given as
# BAO_TOKEN for each command. The key provider falls back to VAULT_TOKEN when BAO_TOKEN is
# missing: never run this stack where the admin's token is exported (runbook opentofu-l2.md).
# Never change the alias: it names the stored metadata.
terraform {
  encryption {
    key_provider "openbao" "l2" {
      key_name                 = "tofu-l2"
      encrypted_metadata_alias = "tofu-l2"
    }

    method "aes_gcm" "l2" {
      keys = key_provider.openbao.l2
    }

    state {
      method   = method.aes_gcm.l2
      enforced = true
    }

    plan {
      method   = method.aes_gcm.l2
      enforced = true
    }
  }
}
