# Client-side encryption of the state and of plan files with OpenBao Transit, as in L2
# (ADR-0067) but with L3's own key. OpenBao's address comes from BAO_ADDR, the token from
# BAO_TOKEN: a child token with the policy `tofu-l3-state` only. The key provider falls back to
# VAULT_TOKEN: never run this stack where the admin's token is exported.
# Never change the alias: it names the stored metadata.
terraform {
  encryption {
    key_provider "openbao" "l3" {
      key_name                 = "tofu-l3"
      encrypted_metadata_alias = "tofu-l3"
    }

    method "aes_gcm" "l3" {
      keys = key_provider.openbao.l3
    }

    state {
      method   = method.aes_gcm.l3
      enforced = true
    }

    plan {
      method   = method.aes_gcm.l3
      enforced = true
    }
  }
}
