# The CI agent's GitHub App (`akasha-ci-agent`)

Design: [ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0070](../adr/0070-runner-identities-approle-and-roles-anywhere.md). The agent on the
runner reads pull requests and reports plans as check runs through a GitHub App owned by the
organisation. The App's private key lives only in OpenBao Transit (`transit/keys/github-app`,
sign only, not exportable); the agent signs the App's JWT there, exchanges it for a one-hour
installation token narrowed to the task, and never holds the key.

| | |
|---|---|
| App | `akasha-ci-agent`, App ID `6134469`, owned by `akasha-platform`, installable on this account only |
| Installation | `190882048`, repository `akasha-platform/akasha` only |
| Permissions | metadata, contents, pull requests: read; checks, issues: write; no events, webhook off |

The IDs are not secrets (`inventories/lab/host_vars/runner.yml`). The key is.

## Create the App (done once, 2026-12-09)

In the organisation's settings, Developer settings, GitHub Apps, New GitHub App: name
`akasha-ci-agent`, homepage the repository, no callback, no user authorization, no device flow,
no setup URL, **webhook not active**, the five repository permissions above and nothing else, no
event, "Only on this account". Then Generate a private key (Brave downloads the `.pem`), and
Install App on `akasha-platform`, only the repository `akasha`. Move the key at once:

```bash
mv ~/Downloads/akasha-ci-agent.*.private-key.pem ~/akasha-private/ && chmod 600 ~/akasha-private/akasha-ci-agent.*.private-key.pem
```

Do not back up `~/akasha-private` while the `.pem` is there.

## Import the key into Transit, then destroy the `.pem`

In the OpenBao session of runbook [openbao-pki.md](openbao-pki.md) ("Every session": tunnel and
admin token in `VAULT_TOKEN`). The key becomes PKCS#8 DER in base64 on a tmpfs, is wrapped by
`bao transit import` with Transit's wrapping key, and the tmpfs copy is shredded. Transit's
defaults keep it inside: not exportable, no plaintext backup, not deletable, no rotation.

```bash
export BAO_ADDR=http://127.0.0.1:8200; K=$(ls ~/akasha-private/akasha-ci-agent.*.private-key.pem)
t=$(umask 077; mktemp -p /dev/shm); openssl pkcs8 -topk8 -nocrypt -in "$K" -outform DER | base64 -w0 > "$t"
BAO_TOKEN="$VAULT_TOKEN" bao transit import transit/keys/github-app @"$t" type=rsa-2048; shred -u "$t"
BAO_TOKEN="$VAULT_TOKEN" bao read -format=json transit/keys/github-app | python3 -c 'import json, sys; d = json.load(sys.stdin)["data"]; print(d["type"], "exportable", d["exportable"], "plaintext_backup", d["allow_plaintext_backup"], "deletion_allowed", d["deletion_allowed"], "imported", d["imported_key"])'
# rsa-2048 exportable False plaintext_backup False deletion_allowed False imported True
```

The public key in Transit must be the `.pem`'s:

```bash
diff <(BAO_TOKEN="$VAULT_TOKEN" bao read -format=json transit/keys/github-app | python3 -c 'import json, sys; print(json.load(sys.stdin)["data"]["keys"]["1"]["public_key"].strip())') \
     <(openssl rsa -in "$K" -pubout 2>/dev/null | sed '/^$/d') && echo "same public key"
BAO_TOKEN="$VAULT_TOKEN" bao read transit/export/signing-key/github-app 2>&1 | tail -1   # refused: not exportable
```

Then the runner's check (below) must pass. Only then destroy the `.pem`; a lost key is replaced
by a new one generated on GitHub (below), not restored:

```bash
shred -u "$K" && ls ~/akasha-private/akasha-ci-agent.* 2>/dev/null | wc -l   # 0
unset K
```

## Check from the runner

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/runner.yml --tags github -e "@$HOME/akasha-private/lab_vms.yml"
cd ../..
ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-github-check'   # ... == all checks passed
```

It signs a JWT through Transit, has GitHub accept it as the App, gets an installation token
narrowed to metadata and contents read, checks that the installation sees only `akasha` and that
the narrowed token cannot create a check run, revokes the token, and checks that the agent can
neither read nor export the key, nor a pull request's job token sign with it.

## Replace the key (lost, leaked, or yearly)

1. On GitHub, the App's General page, Private keys: Generate a private key (a second key; both
   work).
2. Import it under a new name (`transit/keys/github-app-2`, as above), point the path in the
   policy `runner-agent` (stack `openbao`) and `runner_github_transit_key` to it, apply both,
   run the check, destroy the new `.pem`.
3. On GitHub, delete the old key. A leaked key is deleted first: the App stops working until the
   new key is imported.

## Cut the App off at once

On GitHub, the organisation's Installed GitHub Apps, `akasha-ci-agent`: Suspend (reversible) or
Uninstall. Installation tokens already issued stop working.
