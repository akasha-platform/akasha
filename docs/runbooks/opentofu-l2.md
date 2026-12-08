# OpenTofu L2: the state's encryption with OpenBao Transit

Design: [ADR-0032](../adr/0032-ci-states-in-aws-s3.md),
[ADR-0067](../adr/0067-l2-state-bucket-encryption-and-credentials.md). Until CI applies it, the
owner applies L2 from the laptop (P3, step 3c adds the stack `l2-openstack-resources` here).
Its state lives in the second bucket ([aws-ci-state.md](aws-ci-state.md)) and is encrypted by
OpenTofu's `openbao` key provider with the Transit key `tofu-l2`, which the stack `openbao`
creates ([openbao-pki.md](openbao-pki.md), `transit.tf`).

OpenTofu holds only a **child token** of one hour with the policy `tofu-l2-state` (new data
keys from `tofu-l2`, and their unwrapping; nothing else). The admin's token only creates it,
stays in an unexported shell variable, and revokes it at the end: revoking a token revokes its
children. No token is ever on a command line or on the screen.

## Every session

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)" && set -o pipefail
unset VAULT_TOKEN BAO_TOKEN          # OpenTofu falls back to VAULT_TOKEN: never the admin's
# The tunnel, in the background: OpenBao's plain loopback listener, reached through SSH only.
ssh -f -N -o ExitOnForwardFailure=yes -o BatchMode=yes -L 127.0.0.1:8200:127.0.0.1:8200 debian@10.10.0.12
export BAO_ADDR=http://127.0.0.1:8200
# The admin's token (1 h), from the age-encrypted password; asks for the age passphrase.
P=~/akasha-private/openbao; AGE=$(mise which age)
ADMIN=$("$AGE" -d -i $P/identity.age $P/admin-password.age \
  | ssh -o BatchMode=yes debian@10.10.0.12 'BAO_ADDR=http://127.0.0.1:8200 bao login -method=userpass -token-only -no-store username=admin password=-')
# The child token for OpenTofu: tofu-l2-state only, at most what is left of the admin's hour.
L2_TOKEN=$(BAO_TOKEN="$ADMIN" bao token create -policy=tofu-l2-state -no-default-policy \
  -ttl=1h -field=token)
test -n "$ADMIN" && test -n "$L2_TOKEN" && echo "tokens ok"
```

Give the child token to OpenTofu for one command at a time: `BAO_TOKEN=$L2_TOKEN tofu …`.

End of session: revoke the admin's token (and with it the child), close the tunnel:

```bash
printf 'X-Vault-Token: %s\n' "$ADMIN" | curl -sS -H @- -X POST -o /dev/null -w '%{http_code}\n' \
  http://127.0.0.1:8200/v1/auth/token/revoke-self                           # 204
BAO_TOKEN=$L2_TOKEN bao write -f transit/datakey/plaintext/tofu-l2 >/dev/null 2>&1 || echo "child revoked"
unset ADMIN L2_TOKEN BAO_ADDR; pkill -f -- '-L 127.0.0.1:8200:127.0.0.1:8200 debian@10.10.0.12'
```

## The key provider against OpenBao 2.7 (open question A7, step 3b-2)

A throwaway stack with a local state, outside the repository, in the session above. Its state
is kept for the restore test of a snapshot (B13, step 3b-2b), then deleted.

```bash
D=~/akasha-a7-test; mkdir -p -m 700 "$D"
cat > "$D/main.tf" <<'EOF'
terraform {
  encryption {
    key_provider "openbao" "l2" {
      address                  = "http://127.0.0.1:8200"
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

resource "terraform_data" "a7" {
  input = "a7-marker"
}
EOF
t() { tofu -chdir="$D" "$@"; }
BAO_TOKEN=$L2_TOKEN t init -input=false >/dev/null && echo "ok: init"
BAO_TOKEN=$L2_TOKEN t apply -input=false -auto-approve >/dev/null && echo "ok: apply"
python3 -c 'import json,sys; s=json.load(open(sys.argv[1])); print(sorted(s), sorted(s.get("meta", {})))' \
  "$D/terraform.tfstate"                     # [..., 'encrypted_data', ..., 'meta', ...] ['tofu-l2']
grep -q a7-marker "$D/terraform.tfstate" || echo "ok: no clear text in the state"
BAO_TOKEN=$L2_TOKEN t plan -input=false -detailed-exitcode >/dev/null; echo "plan, child token: exit=$?"  # 0
t plan -input=false >/dev/null 2>&1; echo "plan, no token: exit=$?"                                     # 1
# Capture first: with pipefail, a refused `bao` would fail the whole pipe and hide the result.
for c in "write -f transit/datakey/plaintext/tofu-l3" "kv list kv/kolla/passwords" \
  "write -f transit/keys/tofu-l2/rotate"; do
  out=$(BAO_TOKEN=$L2_TOKEN bao $c 2>&1)
  grep -qE 'permission denied|403' <<<"$out" && echo "ok: denied ($c)" || echo "NOT DENIED ($c)"
done
```

Expected: `ok: init`, `ok: apply`, the state's fields and the alias `tofu-l2`, `ok: no clear
text in the state`, exit 0 with the child token and 1 without a token, then three `denied`.

Then, once, whether the key provider falls back to `VAULT_TOKEN` when `BAO_TOKEN` is missing:
with the admin's token in `VAULT_TOKEN` only, for one command.

```bash
VAULT_TOKEN=$ADMIN t plan -input=false >/dev/null 2>&1; echo "plan, VAULT_TOKEN only: exit=$?"
```

Measured on 2026-12-08: exit 0. **The key provider uses `VAULT_TOKEN` when `BAO_TOKEN` is
missing**: in a shell where the admin's token is exported (the session of
[openbao-pki.md](openbao-pki.md)), OpenTofu would hold the admin's token. Never run the L2
stack in that session: open this one, which unsets `VAULT_TOKEN` first. If the tunnel of the
other session is still open, close it (`pkill -f -- '-L 127.0.0.1:8200'`) or reuse it and skip
the `ssh -f` line.
