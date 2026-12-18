# L3: the K3s cluster's identities and path to OpenStack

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

The whole path is tested from the cluster's VMs (step 4c).
