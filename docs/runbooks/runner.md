# The runner (CI agent's VM)

Design: [ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0069](../adr/0069-runner-memory-and-insa-minimum.md),
[ADR-0070](../adr/0070-runner-identities-approle-and-roles-anywhere.md). The VM `runner`
(`10.10.0.13`, 512 MiB) is created by the L0 stack and configured by
`infra/ansible/playbooks/runner.yml` (the same base as the other lab VMs, plus the helper of
its AppRole, tag `approle`). Commands run on the laptop unless stated otherwise.

## The AppRole `runner`

The agent logs in to OpenBao (`core.akasha.internal:8200`, TLS) with the AppRole `runner`. Its
secret ID and every token work from `10.10.0.13` only. The agent's token (policy
`runner-agent`) can only create its jobs' tokens through two token roles:

| Token role | Policies | At most | For |
|---|---|---|---|
| `tofu-pr` | `tofu-l2-state` | 15 minutes | plans of pull requests |
| `tofu-main` | `tofu-l2-state`, `tofu-l2-openstack-read` | 1 hour | plans, applies and drift plans of `main` |

Job tokens have no `default` policy, cannot be renewed, and die with the agent's token. On the
runner, `/etc/akasha/runner-approle/` (root, 0700) holds `role-id`, `secret-id` and
`secret-id-accessor`.

### The OpenBao session on the laptop

The session of runbook [openbao-pki.md](openbao-pki.md) ("Every session"): the tunnel to
`core`'s loopback and the admin's token in `VAULT_TOKEN`. Then:

```bash
export BAO_ADDR=http://127.0.0.1:8200
BAO_TOKEN="$VAULT_TOKEN" bao read -field=token_policies auth/approle/role/runner   # [runner-agent]
```

### Send the secret ID (once, and to rotate it)

The secret ID is created wrapped (5 minutes, one unwrap) and goes through a pipe to the runner,
which unwraps it, logs in once from its own address and stores it. Nothing is printed but the
accessors.

```bash
RID=$(BAO_TOKEN="$VAULT_TOKEN" bao read -field=role_id auth/approle/role/runner/role-id)
W=$(BAO_TOKEN="$VAULT_TOKEN" bao write -wrap-ttl=5m -field=wrapping_token auth/approle/role/runner/secret-id \
  metadata="{\"bootstrap\":\"$(date -u +%F)\"}")
printf '%s\n%s\n' "$RID" "$W" | ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-approle install'
unset W
# unwrapped; secret ID accessor: <accessor>
# stored; login from here works, policies ['default', 'runner-agent']
```

* "unwrap refused": the wrapping token was used or expired. If nobody else used it, create a
  new one. If someone else did, the secret ID inside it is theirs: destroy it (below, by its
  accessor, from `bao list auth/approle/role/runner/secret-id`).
* "login refused ... destroy secret ID accessor <accessor>": the secret ID was unwrapped but
  does not log in from the runner (firewall of step B, DNS, TLS trust). Nothing was stored, and
  that secret ID never expires: destroy it by the accessor printed, fix the cause, start
  again.

**Rotate:** the same, with `install --replace`. The output names the old accessor; destroy it:

```bash
BAO_TOKEN="$VAULT_TOKEN" bao write auth/approle/role/runner/secret-id-accessor/destroy secret_id_accessor=<old accessor>
BAO_TOKEN="$VAULT_TOKEN" bao list auth/approle/role/runner/secret-id    # one accessor left
```

### Check

On the runner, with the stored secret ID: the agent's token, both job tokens, what each may and
may not do, and that the job tokens die with the agent's token.

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-approle check'   # ... == all checks passed
```

The job tokens as OpenBao stores them (bound address, not renewable, child of the agent's
token, lifetime), read from the laptop by accessor, without moving any token: `--keep`
leaves the tokens alive and prints their accessors; the admin reads them, then revokes the
agent's token, which revokes the job tokens.

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-approle check --keep' | grep '^kept:'
for a in <tofu-pr accessor> <tofu-main accessor>; do
  BAO_TOKEN="$VAULT_TOKEN" bao token lookup -format=json -accessor "$a" | python3 -c 'import json, sys; d = json.load(sys.stdin)["data"]; print(d["policies"], d["bound_cidrs"], "renewable", d["renewable"], "orphan", d["orphan"], "creation_ttl", d["creation_ttl"])'
done   # ['tofu-l2-state'] ['10.10.0.13'] renewable False orphan False creation_ttl 900 (3600 for tofu-main)
# explicit_max_ttl reads 0: the role's maximum caps the TTL at creation, and only a maximum
# passed in the create call is stored on the token (OpenBao token_store.go).
BAO_TOKEN="$VAULT_TOKEN" bao token revoke -accessor <agent accessor>
BAO_TOKEN="$VAULT_TOKEN" bao token lookup -accessor <tofu-pr accessor> 2>&1 | tail -1   # ... invalid accessor
```

From another address, a secret ID of the role is refused. A throwaway secret ID, used through
the tunnel (OpenBao sees `127.0.0.1`), then destroyed:

```bash
RID=$(BAO_TOKEN="$VAULT_TOKEN" bao read -field=role_id auth/approle/role/runner/role-id)
T=$(BAO_TOKEN="$VAULT_TOKEN" bao write -format=json -f auth/approle/role/runner/secret-id)
ACC=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["data"]["secret_id_accessor"])' <<<"$T")
python3 -c 'import json, sys; t = json.load(sys.stdin); print(json.dumps({"role_id": sys.argv[1], "secret_id": t["data"]["secret_id"]}))' "$RID" <<<"$T" \
  | bao write auth/approle/login - 2>&1 | grep -m1 -o 'unauthorized.*'   # unauthorized by CIDR restrictions on the role
BAO_TOKEN="$VAULT_TOKEN" bao write auth/approle/role/runner/secret-id-accessor/destroy secret_id_accessor="$ACC" && echo "test secret ID destroyed"
unset T ACC RID
```

### Revoke everything at once

A runner that may be compromised: destroy every secret ID of the role, then revoke the tokens
already issued (the job tokens die with them).

```bash
for a in $(BAO_TOKEN="$VAULT_TOKEN" bao list -format=json auth/approle/role/runner/secret-id | python3 -c 'import json, sys; print(" ".join(json.load(sys.stdin)))'); do
  BAO_TOKEN="$VAULT_TOKEN" bao write auth/approle/role/runner/secret-id-accessor/destroy secret_id_accessor="$a"; done
BAO_TOKEN="$VAULT_TOKEN" bao lease revoke -sync -prefix auth/approle/login
```

The second command revokes the tokens of every AppRole, `core-backup` included (its next daily
run logs in again), and waits until it is done (`-sync`; without it the revocation is only
queued). The job tokens die with the agent's.

## OpenTofu and the provider mirror

Role `runner_tofu` (tag `tofu`, ADR-0071): OpenTofu 1.13.9 (the laptop's pin, checksum from
`mise.lock`) in `/usr/local/bin/tofu`; a filesystem mirror in `/var/lib/akasha-agent/providers`,
filled with `tofu providers mirror` from the lock files of `main` (each package's checksums and
signature are checked before it becomes visible); the jobs' CLI configuration
`/etc/akasha/tofurc` (the mirror only, no direct download); the CI's backend configurations in
`/etc/akasha/runner-agent/` (root-only: the bucket's name; no STS, account-ID or EC2-metadata
call, since the jobs reach S3 only). The run ends with an offline `tofu init` of each stack in a
sandbox like a job's (dynamic user, no network): it must succeed.

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/runner.yml --tags tofu --check --diff -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/runner_aws.yml"
uv run --locked ansible-playbook playbooks/runner.yml --tags tofu -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/runner_aws.yml"   # again: changed=0
cd ../..
```

A version that is not in the mirror makes `tofu init` fail ("no available releases match"):
after a merge that changes a lock file, run the role again. For a pull request's own locked
versions, the agent fills the mirror before the plan (ADR-0071 Updates).
