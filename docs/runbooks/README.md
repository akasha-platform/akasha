# Runbooks

One runbook per alert or known failure mode, written when the failure mode is introduced.

## Template

```markdown
# <Title of the failure>

- **Symptom:** what the alert or the operator sees
- **Impact:** what is broken for whom
- **Diagnosis:** commands to run, what to look for
- **Mitigation:** steps to restore service
- **Escalation / rollback:** what to do if mitigation fails
- **Links:** ADRs, research notes, dashboards
```

## Writing command blocks

Lessons from the lab, for the commands of a runbook or a step:
* **`ssh` inside a script read on stdin** (`ssh host 'bash -s' <<'EOF'`): give the inner `ssh`
  `-n`. Without it, that `ssh` reads the rest of the script, and bash ends early without an
  error.
* **An `ERR` trap with `set -E`** also fires inside `$( … )`, and `grep -c` exits 1 when it
  counts 0. Run `trap - ERR` before the cleanup (such as `akasha-kolla-passwords clean`), or the
  trap stops the script before it.
* **A sampler in a transient unit** (`systemd-run`) ends its own loop with exit code 0.
  `RuntimeMaxSec` stops it with a timeout, which systemd counts as failed: on `insa`, the unit
  then stays in `systemctl --failed` until `systemctl reset-failed` (ADR-0055).
* **A script run as `akasha` on the bastion** (`sudo -iu akasha bash -s`) starts in the home
  directory: `cd ~/akasha` first. mise finds `uv` through the repository's `mise.toml`, so
  outside it every `mise exec -- uv run …` fails ("uv couldn't exec process").
* **Stop early:** start such a script with one cheap call that must work (for OpenStack,
  `O token issue`) and `exit 1` if it fails, instead of letting every later command fail.
* **`ssh-keygen` in a script read on stdin:** remove the old key files first. If the key exists,
  `ssh-keygen` asks "Overwrite (y/n)?" and reads the answer from the script itself.
* **`ssh -t` prints "Connection to <address> closed"** when the session ends. With `insa`,
  that address is the host's Tailscale address: add `-o LogLevel=error`, so that it does not
  end up in a log, a pull request or a chat.
* **A check for leftovers stops the script:** a count such as "resources named `p7b-`: 0"
  must `exit 1` when it is not 0. A count that is only printed lets a second run create a
  second set of resources with the same names.
* **`comm` compares in the C locale:** sort both files with `LC_ALL=C sort` and run
  `LC_ALL=C comm`. With another locale, `comm` stops with "not in sorted order".
* **Absolute paths in a block pasted into a terminal** (`cd "$R/infra/…"`, not `cd infra/…` then
  `cd ../..`). Pasted in another terminal or directory, a relative block half-runs: on
  2026-12-26 the `apply` failed but the next `ssh-keygen -R` lines still removed live host keys.
* **A destructive line runs only after what it needs succeeded:** chain with `&&`, or capture a
  state and test it (`[ "$X" = "empty cluster removed" ] && …`). Separate lines run on after a
  failure.
* **No `| tail` on a long run** (a playbook): tail prints only at the end, and a block that looks
  hung invites a Ctrl+C in the middle.
* **Before typing a password a command asks for** (`age`, `sudo -t`), check that its prompt is the
  last line: a browser started from the same terminal (`aws login`) keeps writing logs over it.

## Index

* [opentofu-l0.md](opentofu-l0.md) — OpenTofu L0 stack: passphrase in the keyring, init/plan/apply,
  checks of the encrypted state and the lock, off-AWS copy, provider supply chain, roll back
* [host-storage.md](host-storage.md) — host LVM storage: images volume not mounted, restore the
  partition table, undo the layout, grow `lv_images`
* [host-network.md](host-network.md) — lab bridges: check, missing bridge, change a bridge
  safely, overlay MTU, NetworkManager taking a bridge
* [aws-l0-state.md](aws-l0-state.md) — AWS bucket and IAM users for the L0 OpenTofu state:
  administrator user, bucket, least-privilege user, read-back, checks, roll back
* [opentofu-l2.md](opentofu-l2.md) — OpenTofu L2: the session with a child token for the Transit
  key `tofu-l2`, the key provider's test (A7)
* [aws-ci-state.md](aws-ci-state.md) — AWS bucket for the L2 and L3 OpenTofu states: bucket,
  policy `akasha-ci-state` on `akasha-l0`, read-back, checks, partial backend, roll back
* [aws-runner.md](aws-runner.md) — the runner's access to the state's bucket: trust anchor, role,
  profiles, private file, the runner's helper and renewal, check, cut access, roll back
* [backups.md](backups.md) — off-site backups: bucket and IAM user, restic password, session,
  back up, restore, check the lock, retention, undo an attack; core's daily OpenBao backup
  (user, AppRole, init, check, restore OpenBao, key rotation); the OpenStack database's and the K3s
  cluster's etcd; failure modes
* [openbao-pki.md](openbao-pki.md) — OpenBao's configuration with OpenTofu: AWS policy and
  passphrase, session (tunnel, token), the intermediate CA, checks, off-AWS copy, failure modes
* [pki-root-ca.md](pki-root-ca.md) — offline root CA: files, check, use the key, make the root,
  lost passphrase or laptop, leaked key, constraint violations, expiry
* [host-reboot.md](host-reboot.md) — reboot `insa` (only with the owner on site): record the
  state, stop the lab, reboot, compare, start the lab router first (`lab-start.sh`), unseal,
  check (`lab-health.sh`)
* [host-oom-order.md](host-oom-order.md) — OOM order of the lab VMs: values, run, check,
  a restarted VM, a failing service, after an OOM kill, remove
* [host-memory-alert.md](host-memory-alert.md) — `insa`'s memory to healthchecks.io: the alert,
  the check and its private file, run, check, test the alert path, turn off
* [network-filters.md](network-filters.md) — libvirt network filters of the router, the bastion,
  `core` and the runner on `br-mgmt` (anti-spoofing): try, apply, check, take off.
* [host-firewall.md](host-firewall.md) — lab firewall and NAT: run with the private campus
  prefixes, check after reboot, what removes the rules, test with a fake lab VM, roll back
* [host-tailscale.md](host-tailscale.md) — Tailscale subnet routes to the lab: what is set,
  tailnet policy template, check, test with a fake lab router, overlapping local network, roll
  back
* [host-upgrade.md](host-upgrade.md) — upgrade `insa` (Debian point releases) and reboot safely
  over Tailscale; stale package lists
* [lab-vms.md](lab-vms.md) — lab VMs: console password, Ansible runs, serial console, add a
  VM (host key check), locked out of SSH, roll back `vm_base`
* [bastion.md](bastion.md) — bastion: the `akasha` user, update the code, run a playbook from
  the bastion, bump the pinned mise
* [core.md](core.md) — `core`: OpenBao (state, checks, secrets on the laptop, unseal, heartbeat
  to healthchecks.io, restart,
  admin login, its TLS certificate, reach it over TLS, audit log, initialisation, bump the
  pinned version), host firewall
* [github-app.md](github-app.md) — the CI agent's GitHub App: its settings, the key's import into
  Transit and destruction, the runner's check, replace the key, cut the App off
* [ci-agent.md](ci-agent.md) — the CI agent's plans of pull requests: check runs and their
  meaning, `/plan`, the alert, the check and private file, install, probe, plans kept, turn it off
* [runner.md](runner.md) — the CI agent's VM: its AppRole, send or rotate the secret ID, check,
  refusal from another address, revoke everything
* [router.md](router.md) — edge router DNS (Unbound), time (chrony), firewall and forwarding:
  run, check, DNS not answering, add a name, lost time sources, commit-confirmed loading,
  locked out, fake-client test, roll back
* [openstack-deploy.md](openstack-deploy.md) — OpenStack with Kolla-Ansible: a Kolla session,
  prepare the nodes (Docker pins, Cinder's volume group), bootstrap, pull and record digests,
  prechecks, a service added later (pull its tag only), deploy and its checks (Prometheus'
  targets, Octavia), smoke test with CirrOS and a load balancer, change a setting (`reconfigure`),
  Horizon (browser trust, login, turning it off), the nodes' host firewall (one node at a time,
  checks, rollback), failure modes
* [home-node.md](home-node.md) — the home node (tagged laptop at home): before the first run,
  run the role (`-K`), what it sets, its firewall next to Tailscale's rules, SSH fails,
  Tailscale's rules missing, apt would purge more
* [home-monitoring.md](home-monitoring.md) — Prometheus, Alertmanager and the node exporter on the
  home node: before the first run, run the role, web interfaces over `ssh -L`, targets and
  alerts, bump a release, a target down, x509 errors, a service killed, removal
* [opentofu-l3.md](opentofu-l3.md) — the K3s cluster's OpenStack identities (create, check and
  replace the application credentials of `tofu-l3` and `k3s-cloud`), its path to the APIs, and
  its VMs (stack `l3-k8s`: apply, check, replace one)
* [k3s.md](k3s.md) — the K3s cluster: install or change it, `kubectl` from the laptop, the server's
  token, the pods' network, volumes, upgrade
