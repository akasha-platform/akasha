# L3: the K3s cluster's identities, path to OpenStack and VMs

Design: [ADR-0066](../adr/0066-l2-openstack-resources.md) (users, roles, network),
[ADR-0074](../adr/0074-k3s-vms-disks-access-and-first-apply.md) (VMs, access, who applies).

| User (domain `akasha`) | Used by | Roles on `k8s` | Secret in OpenBao |
|---|---|---|---|
| `tofu-l3` | OpenTofu, the L3 stack | `member` | `kv/openstack/tofu-l3` |
| `k3s-cloud` | the cluster's cloud provider and Cinder CSI driver | `member`, `load-balancer_member` | `kv/openstack/k3s-cloud` |

## The application credentials (once, step 4b)

`infra/scripts/k8s_credential.py` runs on the bastion with the admin's `clouds.yaml` of a Kolla
session and prints one line of JSON, which the laptop writes straight into OpenBao: the secret
is never on a screen or a disk. No credential has an expiry.

From the laptop, at the repository's root: the Kolla session (runbook
[bastion.md](bastion.md), "Every Kolla run") and the OpenBao session of
[opentofu-l2.md](opentofu-l2.md) ("Every session", which gives `$ADMIN`). Then, for each user:

```bash
B='sudo -iu akasha env OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal mise exec -C /home/akasha/akasha -- uv run --project /home/akasha/akasha --locked --group openstack --quiet python -P -'
for u in tofu-l3 k3s-cloud; do
  BAO_TOKEN="$ADMIN" bao token capabilities kv/data/openstack/$u | grep -q create || { echo "STOP: OpenBao would refuse $u"; break; }
  ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 "$B $u" < infra/scripts/k8s_credential.py \
    | BAO_TOKEN="$ADMIN" bao kv put -cas=0 -format=json kv/openstack/$u - \
    | python3 -c 'import json,sys; print("kv version", json.load(sys.stdin)["data"]["version"])' || break
done
# set a random password for tofu-l3, kept nowhere
# created application credential tofu-l3 on k8s, roles member, without expiry
# kv version 1, then the same for k3s-cloud (load-balancer_member and member). `reader` may be
# listed too: `member` implies it
```

`-cas=0` writes only if the secret does not exist yet. If the credential was created but `bao`
failed (the token expired, the tunnel closed), its secret is lost: replace it (below).

Check: each credential logs in to the public endpoint, on `k8s`, with its roles only, and the
admin's calls are refused (listing the cloud's users):

```bash
for u in tofu-l3 k3s-cloud; do (
  umask 077; t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
  BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/$u \
    | python3 -c 'import json,sys; d=json.load(sys.stdin)["data"]["data"]; print(json.dumps({"auth": {"identity": {"methods": ["application_credential"], "application_credential": {"id": d["id"], "secret": d["secret"]}}}}))' \
    | curl -sS --cacert infra/pki/akasha-root-ca.crt -H 'Content-Type: application/json' --data-binary @- \
        -D "$t/h" -o "$t/b" https://api.akasha.internal:5000/v3/auth/tokens
  python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["token"]; print(t["user"]["name"], t["project"]["name"], sorted(r["name"] for r in t["roles"]))' "$t/b"
  tr -d '\r' < "$t/h" | sed -n 's/^x-subject-token: /X-Auth-Token: /Ip' > "$t/a"
  curl -sS --cacert infra/pki/akasha-root-ca.crt -H "@$t/a" -o /dev/null -w '  list users: HTTP %{http_code}\n' https://api.akasha.internal:5000/v3/users
); done
# tofu-l3 k8s ['member', 'reader']                           list users: HTTP 403
# k3s-cloud k8s ['load-balancer_member', 'member', 'reader']  list users: HTTP 403
```

End: `ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 'sudo -iu akasha akasha-kolla-passwords clean'`,
then the end of the OpenBao session.

### Replace a credential (lost or leaked)

In the same two sessions, delete it, then run the block above for that user only:

```bash
u=k3s-cloud   # or tofu-l3
ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 "sudo -iu akasha env OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal mise exec -C /home/akasha/akasha -- uv run --project /home/akasha/akasha --locked --group openstack --quiet python -P - $u" <<'PY'
import sys, openstack
c = openstack.connect()
user = c.identity.find_user(sys.argv[1], ignore_missing=False, domain_id=c.identity.find_domain("akasha").id)
for item in list(c.identity.application_credentials(user.id)):
    c.identity.delete_application_credential(user.id, item.id)
    print("deleted", item.name)
PY
BAO_TOKEN="$ADMIN" bao kv metadata delete kv/openstack/$u
```

## The path from the cluster to the APIs

Instances reach `10.10.0.101` (the public endpoints) on 5000, 8774, 8776, 9696 and 9876 only:
Keystone, Nova, Cinder, Neutron and Octavia, the services that cloud-provider-openstack 1.37.1
calls. Two firewalls hold the same list, and both must change together:
* the edge router, from `ext` to `mgmt`: role `router_firewall` (runbook [router.md](router.md));
* `os-ctl01`, from `10.20.0.0/24`: role `os_node_firewall` (runbook
  [openstack-deploy.md](openstack-deploy.md), "8. Host firewall").

The controller's part, tested from the router with its address on `ext` as the source:

```bash
ssh -o LogLevel=error debian@10.10.0.1 'python3 - <<EOF
import socket
for port in (5000, 8774, 8776, 9696, 9876, 443, 6080, 9292, 22):
    s = socket.socket(); s.settimeout(2); s.bind(("10.20.0.1", 0))
    try: s.connect(("10.10.0.101", port)); r = "open"
    except OSError: r = "closed"
    print(port, r)
EOF'
# the first five open, the last four closed
```

The whole path is tested from the cluster's VMs ("Check the VMs" below).

## The stack `l3-k8s`: the cluster's VMs (step 4c)

`infra/opentofu/live/l3-k8s` holds the three VMs, their ports, security groups and server group,
the SSH key and the server's floating IP. The owner applies it from the laptop until step 4h. Its
state is in the bucket of L2, encrypted with the Transit key `tofu-l3`.

Once, the private backend configuration (as for L2, [aws-ci-state.md](aws-ci-state.md) §6), then a
restic backup of `~/akasha-private` ([backups.md](backups.md)):

```bash
. ~/akasha-private/aws-ci-state.env
(umask 077; printf 'bucket       = "%s"\nkey          = "%s"\nregion       = "eu-west-3"\nuse_lockfile = true\n' \
  "$BUCKET" "$KEY_L3" > ~/akasha-private/l3.s3.tfbackend)
sed "s/$BUCKET/<bucket>/" ~/akasha-private/l3.s3.tfbackend
```

### Every session

In a new terminal (never one where the admin's token is exported):

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)" && set -o pipefail
unset VAULT_TOKEN BAO_TOKEN OS_APPLICATION_CREDENTIAL_ID OS_APPLICATION_CREDENTIAL_SECRET   # else "session ok" may come from an old one
aws login --profile akasha-l0 --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # when the session has expired
export AWS_PROFILE=akasha-l0 AWS_REGION=eu-west-3 BAO_ADDR=http://127.0.0.1:8200
export TF_VAR_ssh_public_key="$(cat ~/.ssh/id_ed25519.pub)"
ssh -f -N -o ExitOnForwardFailure=yes -o BatchMode=yes -L 127.0.0.1:8200:127.0.0.1:8200 debian@10.10.0.12
P=~/akasha-private/openbao; AGE=$(mise which age)
ADMIN=$("$AGE" -d -i $P/identity.age $P/admin-password.age \
  | ssh -o BatchMode=yes debian@10.10.0.12 'BAO_ADDR=http://127.0.0.1:8200 bao login -method=userpass -token-only -no-store username=admin password=-')
L3_TOKEN=$(BAO_TOKEN="$ADMIN" bao token create -policy=tofu-l3-state -no-default-policy -ttl=1h -field=token)
eval "$(BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/tofu-l3 | python3 -c 'import json,shlex,sys; d=json.load(sys.stdin)["data"]["data"]; print("export OS_APPLICATION_CREDENTIAL_ID=" + shlex.quote(d["id"]) + " OS_APPLICATION_CREDENTIAL_SECRET=" + shlex.quote(d["secret"]))')"
test -n "$ADMIN" && test -n "$L3_TOKEN" && test -n "$OS_APPLICATION_CREDENTIAL_SECRET" && echo "session ok"
```

```bash
cd infra/opentofu/live/l3-k8s
BAO_TOKEN=$L3_TOKEN tofu init -input=false -backend-config="$HOME/akasha-private/l3.s3.tfbackend"   # once per checkout
BAO_TOKEN=$L3_TOKEN tofu plan -input=false -out=l3.plan
BAO_TOKEN=$L3_TOKEN tofu apply l3.plan
BAO_TOKEN=$L3_TOKEN tofu plan -input=false          # No changes.
```

Check the laptop's link first (runbook [router.md](router.md), "Firewall and forwarding"): an answer
lost during the apply can leave a VM that the state does not know. If it fails, keep
`errored.tfstate` (the state that could not be sent) and look before running again. `Saved plan is
stale` means that the state changed since the plan, often because the apply already went through:
`tofu state list` and a new plan tell.

After every apply, the copy off AWS (B14), then restic:

```bash
. ~/akasha-private/aws-ci-state.env
aws s3 cp --only-show-errors "s3://$BUCKET/$KEY_L3" ~/akasha-private/backups/l3-terraform.tfstate.$(date -u +%Y%m%dT%H%M%SZ)
```

End:

```bash
printf 'X-Vault-Token: %s\n' "$ADMIN" | curl -sS -H @- -X POST -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8200/v1/auth/token/revoke-self   # 204
unset ADMIN L3_TOKEN BAO_ADDR OS_APPLICATION_CREDENTIAL_ID OS_APPLICATION_CREDENTIAL_SECRET
pkill -f -- '-L 127.0.0.1:8200:127.0.0.1:8200 debian@10.10.0.12'
```

### Check the VMs

In the session, from the repository's root:

```bash
V="uv run --isolated --locked --only-group openstack --quiet python infra/scripts/k3s_vms.py"
$V        # three VMs ACTIVE, the workers on two computes; any line "WRONG" is a failure
$V --known-hosts > /tmp/k3s-hosts && ssh-keygen -lf /tmp/k3s-hosts && cat /tmp/k3s-hosts >> ~/.ssh/known_hosts
S=$(cd infra/opentofu/live/l3-k8s && BAO_TOKEN=$L3_TOKEN tofu output -raw server_floating_ip)
ssh -o LogLevel=error debian@$S 'hostname; echo "from ${SSH_CLIENT%% *}"; cloud-init status; free -m | sed -n 2p'   # from 10.255.255.1
for w in 192.168.10.21 192.168.10.22; do ssh -o LogLevel=error -J debian@$S debian@$w 'hostname; cloud-init status'; done
```

The host keys come from the console, which Nova hands over TLS: no key is accepted on trust. Read
them soon after the first boot; the console keeps a limited history.

From the bastion, 22 and 6443 of the server must stay closed; from the home node, 22 (since step
4g-1c the tailnet grants it 6443, for the probe of the API, ADR-0079):

```bash
for hp in "debian@10.10.0.10:22 6443" "akasha-home:22"; do ssh -o LogLevel=error ${hp%%:*} "for p in ${hp#*:}; do timeout 4 bash -c '</dev/tcp/$S/'\$p 2>/dev/null && echo \"\$(hostname) \$p OPEN (wrong)\" || echo \"\$p closed\"; done"; done
```

The path to the APIs, whole this time (router, `os-ctl01`), from the server (its floating IP as
the source) and a worker (the project router's address):

```bash
cat > /tmp/ports.py <<'EOF'
import socket
for port in (5000, 8774, 8776, 9696, 9876, 443, 6080, 9292, 22):
    s = socket.socket(); s.settimeout(2)
    try: s.connect(("10.10.0.101", port)); r = "open"
    except OSError: r = "closed"
    print(port, r, end="; ")
print()
EOF
ssh -o LogLevel=error debian@$S python3 - < /tmp/ports.py
ssh -o LogLevel=error -J debian@$S debian@192.168.10.21 python3 - < /tmp/ports.py
# both: the first five open, the last four closed
```

### Replace one VM, or give it a new Debian image

The stack ignores a new image: the provider would apply it as a **Nova rebuild, shown as a change
in place ("0 to destroy")**, which wipes the root disks of the three VMs at once. A VM takes the
image of `images.json` when it is replaced on purpose, one at a time, and keeps its address:

```bash
BAO_TOKEN=$L3_TOKEN tofu plan -input=false -replace='openstack_compute_instance_v2.node["k3s-worker-1"]' -out=l3.plan   # 1 to add, 1 to destroy
```

Once K3s runs, a replaced VM is a new machine under an old name: its OpenStack ID changes, and K3s
refuses a second machine with the name of a known node. For a worker:
1. `kubectl drain k3s-worker-1 --ignore-daemonsets --delete-emptydir-data`: its pods move;
2. the plan above, and its apply;
3. `kubectl delete node k3s-worker-1`: K3s forgets the old machine and its password;
4. `ssh-keygen -R 192.168.10.21`, then the new host key as above;
5. the playbook ([k3s.md](k3s.md)): the new machine joins and gets its new identity.

Not tried yet (step 4g). Replacing the server loses etcd, which must then be restored from a snapshot
(step 4f).
