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
was kept for the restore test of a snapshot (B13, step 3b-2b, passed on 2026-12-08; runbook
[backups.md](backups.md), "Restore OpenBao"), then deleted.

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

## The laptop resolves the APIs' name (once per laptop, step 3b-3)

Keystone's catalog gives the public endpoints as `https://api.akasha.internal:<port>`; the
router's DNS does not answer the tailnet (ADR-0067). One line, marked as akasha's:

```bash
grep -qF '# akasha (ADR-0067)' /etc/hosts \
  || echo '10.10.0.101 api.akasha.internal  # akasha (ADR-0067)' | sudo tee -a /etc/hosts >/dev/null
getent hosts api.akasha.internal                     # 10.10.0.101     api.akasha.internal
```

Undo: `sudo sed -i '/# akasha (ADR-0067)$/d' /etc/hosts`.

## The credential of `tofu-l2` (once, step 3b-3)

OpenTofu reaches OpenStack as the user `tofu-l2` (role `admin` on the project `admin`) with its
application credential, never with the Kolla `admin` password (ADR-0066, ADR-0067). The script
`infra/scripts/tofu_l2_credential.py` creates both on the bastion, with the admin's
`clouds.yaml` of a Kolla session, and prints one line of JSON that the laptop writes straight
into OpenBao with the admin's token: the secret is never on a screen or a disk, and the Kolla
`admin` password never leaves the bastion. The credential has no expiry (reviewed when CI takes
over, step 3d).

From the laptop, at the repository's root. First the Kolla session on the bastion (runbook
[bastion.md](bastion.md), "Every Kolla run"):

```bash
mise exec -- uv run --locked --quiet python infra/opentofu/scripts/tofu_passphrase.py --service akasha-openbao --plain operator \
  | ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 'sudo -iu akasha akasha-kolla-passwords read'
```

Then the OpenBao session above ("Every session", which gives `$ADMIN`). Before creating
anything, check that OpenBao will take the secret: a credential whose secret is lost after its
creation cannot be read again.

```bash
BAO_TOKEN="$ADMIN" bao token capabilities kv/data/openstack/tofu-l2      # includes create
BAO_TOKEN="$ADMIN" bao kv metadata get kv/openstack/tofu-l2 2>&1 | head -1  # No value found at …
```

Then create, and write with `-cas=0` (only if the secret does not exist yet):

```bash
B='sudo -iu akasha env OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal mise exec -C /home/akasha/akasha -- uv run --project /home/akasha/akasha --locked --group openstack --quiet python -P -'
ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 "$B" < infra/scripts/tofu_l2_credential.py \
  | BAO_TOKEN="$ADMIN" bao kv put -cas=0 -format=json kv/openstack/tofu-l2 - \
  | python3 -c 'import json,sys; print("kv version", json.load(sys.stdin)["data"]["version"])'
# created user tofu-l2 (<id>) in the Default domain
# assigned role admin on project admin
# created application credential tofu-l2, without expiry
# kv version 1
```

A failure after the user's creation deletes the user (`ERROR: …; deleting user tofu-l2`):
stdout stays empty, `bao` refuses the empty input (`Failed to parse K=V data: EOF`), the last
`python3` prints a `JSONDecodeError`, and nothing is written. If the credential was created but
`bao` failed (the token expired, the tunnel closed), its secret is lost: delete the user (below)
and run again.

Checks: the secret's fields, a login to Keystone's public endpoint with the credential (HTTP
201; the token, in a response header, is not printed), and a second run refused:

```bash
BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/tofu-l2 \
  | python3 -c 'import json,sys; d=json.load(sys.stdin)["data"]; print(sorted(d["data"]), "version", d["metadata"]["version"])'
r=$(umask 077; mktemp)
BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/tofu-l2 \
  | python3 -c 'import json,sys; d=json.load(sys.stdin)["data"]["data"]; print(json.dumps({"auth": {"identity": {"methods": ["application_credential"], "application_credential": {"id": d["id"], "secret": d["secret"]}}}}))' \
  | curl -sS --cacert infra/pki/akasha-root-ca.crt -H 'Content-Type: application/json' --data-binary @- \
      -o "$r" -w 'HTTP %{http_code}\n' https://api.akasha.internal:5000/v3/auth/tokens
python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["token"]; print(t["user"]["name"], t["project"]["name"], sorted(r["name"] for r in t["roles"]), t.get("expires_at"))' "$r"
rm -f "$r"
ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 "$B" < infra/scripts/tofu_l2_credential.py; echo "second run: exit=$?"
```

Expected: `['id', 'secret'] version 1`, `HTTP 201`,
`tofu-l2 admin ['admin', 'manager', 'member', 'reader']` (Keystone's bootstrap makes `admin`
imply `manager`, `manager` imply `member`, `member` imply `reader`) and the token's expiry, then
`STOP: user tofu-l2 exists; …` and `second run: exit=1`.

End: `ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 'sudo -iu akasha akasha-kolla-passwords clean'`,
then the end of the OpenBao session above.

Replace the credential (lost or leaked), in a Kolla session: on the bastion, as `akasha`,

```bash
cd ~/akasha/infra/kolla
OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal \
  mise exec -- uv run --locked openstack user delete --domain Default tofu-l2   # its credentials go with it
```

then, from the laptop with the admin's token,
`BAO_TOKEN="$ADMIN" bao kv metadata delete kv/openstack/tofu-l2`, and this section again.

## The stack `l2-openstack-resources` (step 3c)

Design: [ADR-0066](../adr/0066-l2-openstack-resources.md). The domain `akasha` and the project
`k8s`, three users without a password (`dhuy21`, `k3s-cloud`, `tofu-l3`) and their roles on
`k8s`, the quotas, the networks `ext` and `k8s-net` with the router `k8s-router`, the Debian 13
image shared with `k8s`, and three flavors private to `k8s`. Applied as `tofu-l2` (its
application credential, "The credential of `tofu-l2`" above), with the state in the second
bucket ([aws-ci-state.md](aws-ci-state.md)) encrypted by `tofu-l2` (the child token).

### Every session

In a new terminal (never one where the admin's token is exported):

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)" && set -o pipefail
aws login --profile akasha-l0 --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # when the session has expired
export AWS_PROFILE=akasha-l0 AWS_REGION=eu-west-3
```

then the block of "Every session" above (the tunnel, `$ADMIN`, `$L2_TOKEN`), then:

```bash
# The credential of tofu-l2 for this shell only: OpenStack's provider reads it from these two
# variables. The values never reach the screen.
eval "$(BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/tofu-l2 | python3 -c 'import json,shlex,sys; d=json.load(sys.stdin)["data"]["data"]; print("export OS_APPLICATION_CREDENTIAL_ID=" + shlex.quote(d["id"]) + " OS_APPLICATION_CREDENTIAL_SECRET=" + shlex.quote(d["secret"]))')"
test -n "$OS_APPLICATION_CREDENTIAL_SECRET" && echo "credential ok"
uv run --locked python infra/opentofu/scripts/fetch_image.py debian13   # the cached image, checked
cd infra/opentofu/live/l2-openstack-resources
BAO_TOKEN=$L2_TOKEN tofu init -input=false -backend-config="$HOME/akasha-private/l2.s3.tfbackend"   # once per checkout
BAO_TOKEN=$L2_TOKEN tofu plan -input=false -out=l2.plan
BAO_TOKEN=$L2_TOKEN tofu apply l2.plan
```

The plan file is encrypted too (`enforced`). The first apply uploads the image (342 MB) from
the laptop through the tailnet.

**An image upload that ends in an error** (on 2026-12-08, an HTTP 503 from Glance while
OpenTofu waited for the image) leaves the image tainted, and the next plan replaces it. First
check what Glance holds: when the image is `active` and the SHA-512 Glance computed matches the
pin, keep it with `BAO_TOKEN=$L2_TOKEN tofu untaint openstack_images_image_v2.debian13`
instead of uploading 342 MB again. With a token of `tofu-l2` in a variable, never printed:

```bash
TOK=$(python3 -c 'import json,os; print(json.dumps({"auth": {"identity": {"methods": ["application_credential"], "application_credential": {"id": os.environ["OS_APPLICATION_CREDENTIAL_ID"], "secret": os.environ["OS_APPLICATION_CREDENTIAL_SECRET"]}}}}))' \
  | curl -sS --cacert ../../../pki/akasha-root-ca.crt -H 'Content-Type: application/json' --data-binary @- -D - -o /dev/null https://api.akasha.internal:5000/v3/auth/tokens \
  | awk 'tolower($1)=="x-subject-token:" {print $2}' | tr -d '\r')
printf 'X-Auth-Token: %s\n' "$TOK" | curl -sS --cacert ../../../pki/akasha-root-ca.crt -H @- https://api.akasha.internal:9292/v2/images/<image-id> \
  | python3 -c 'import json,sys; i=json.load(sys.stdin); pin=json.load(open("../l0-host/images.json"))["debian13"]; print(i["status"], i["size"] == pin["size"], i.get("os_hash_value") == pin["sha512"])'
unset TOK                                     # active True True: untaint
```

End of session: `unset OS_APPLICATION_CREDENTIAL_ID OS_APPLICATION_CREDENTIAL_SECRET`, then the
end of the OpenBao session above.

### Off-AWS copy after every apply (B14)

```bash
. ~/akasha-private/aws-ci-state.env
aws s3 cp --only-show-errors "s3://$BUCKET/$KEY_L2" \
  ~/akasha-private/backups/l2-terraform.tfstate.$(date -u +%Y%m%dT%H%M%SZ)
```

Then back up `~/akasha-private` with restic (runbook [backups.md](backups.md)). The copy is
encrypted by `tofu-l2`: it needs OpenBao (or a restored snapshot of it) to be read.

### The daily user's password (once)

The stack creates `dhuy21` without a password, so that none sits in the state. The owner sets
it once on the bastion, in a Kolla session (runbook [openstack-deploy.md](openstack-deploy.md),
the function `O`), typing it at the prompt:

```bash
O user set --domain akasha --password-prompt dhuy21
```

Horizon: domain `akasha`, user `dhuy21`. A forgotten password is set again the same way.

### Provider supply chain

`terraform-provider-openstack/openstack` 3.5.1 is signed: `tofu init` reports "signed, key ID
4F80527A391BEFD2", the key the OpenTofu registry holds for the provider, and checks the
`zh:` hashes of `.terraform.lock.hcl` against its signed `SHA256SUMS`. Re-lock at every version
change (`tofu providers lock -platform=linux_amd64`), after the release cooldown (ADR-0022).
