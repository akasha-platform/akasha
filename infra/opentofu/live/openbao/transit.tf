# Transit keys that encrypt the OpenTofu states of L2 and L3 (ADR-0032, ADR-0067): OpenTofu's
# `openbao` key provider asks for a data key wrapped by one of them on every write, and stores
# only the wrapped key with the state. One key per state. No key can be exported or backed up
# in clear (both settings are one-way): the keys are backed up by core's daily Raft snapshots
# (ADR-0049; open question B13 answered in ADR-0067). The mount also holds the GitHub App's key
# `github-app`, imported by hand (runbook github-app.md) and not managed here: its material
# cannot be in a state.
resource "vault_mount" "transit" {
  path        = "transit"
  type        = "transit"
  description = "Keys of the OpenTofu states of L2 and L3 (ADR-0067)"

  # Disabling the mount deletes the keys: every state they encrypt becomes unreadable.
  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_transit_secret_backend_key" "tofu_state" {
  for_each = toset(["tofu-l2", "tofu-l3"])

  backend                = vault_mount.transit.path
  name                   = each.key
  type                   = "aes256-gcm96"
  deletion_allowed       = false
  exportable             = false
  allow_plaintext_backup = false

  lifecycle {
    prevent_destroy = true
  }
}

resource "vault_policy" "tofu_l2_state" {
  name   = "tofu-l2-state"
  policy = <<-EOT
    # OpenTofu's openbao key provider for the L2 state (ADR-0067): get a new data key wrapped by
    # tofu-l2, and unwrap a stored one. Nothing else: not the key's settings, not tofu-l3.
    path "${vault_mount.transit.path}/datakey/plaintext/${vault_transit_secret_backend_key.tofu_state["tofu-l2"].name}" {
      capabilities = ["update"]
    }
    path "${vault_mount.transit.path}/decrypt/${vault_transit_secret_backend_key.tofu_state["tofu-l2"].name}" {
      capabilities = ["update"]
    }
  EOT
}

resource "vault_policy" "tofu_l3_state" {
  name   = "tofu-l3-state"
  policy = <<-EOT
    # The same for the L3 state (ADR-0074), with its own key: a token of one layer cannot read
    # the state of the other.
    path "${vault_mount.transit.path}/datakey/plaintext/${vault_transit_secret_backend_key.tofu_state["tofu-l3"].name}" {
      capabilities = ["update"]
    }
    path "${vault_mount.transit.path}/decrypt/${vault_transit_secret_backend_key.tofu_state["tofu-l3"].name}" {
      capabilities = ["update"]
    }
  EOT
}
