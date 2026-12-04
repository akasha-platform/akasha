# Home node: Prometheus, Alertmanager and the node exporter

Design: [ADR-0059](../adr/0059-monitoring-at-home.md). The home node scrapes the lab's exporters
(Kolla's) over the tailnet and keeps the metrics on its own disk, outside `insa`'s failure domain.
Role `home_monitoring`, in `infra/ansible/playbooks/home.yml` (tag `monitoring`).

## Before the first run

* **The home node's base** is in place (role `home_base`, [home-node.md](home-node.md)).
* **Tailnet:** the policy grants `tag:akasha-home` each exporter's address and port, and nothing
  else (template and tests in [host-tailscale.md](host-tailscale.md)).
* **Routes:** the home node accepts `insa`'s routes to the lab. First check that no home network
  overlaps the lab: `ssh akasha-home ip -4 route show table main` must list nothing inside
  10.10.0.0/24 or 10.20.0.0/24 (Tailscale's routes, in table 52, would hide it). Then, once, from
  the work laptop: `ssh -t akasha-home sudo tailscale set --accept-routes` (the tag is kept; no
  new login). The role checks the overlap again at every run and stops if it finds one.

## Run the role

```bash
cd infra/ansible
uv run ansible-playbook playbooks/home.yml -K --tags monitoring --check --diff
uv run ansible-playbook playbooks/home.yml -K --tags monitoring
uv run ansible-playbook playbooks/home.yml -K --tags monitoring    # second run: changed=0
```

A dry run never runs the handlers (restart, reload). Before the first real run it lists the
directories, files and units it would write, not the downloads, the unpacking, the links or the
services. Once the cache exists, a dry run compares a release already downloaded with its
checksum, and only sends a `HEAD` request for a new one.

What the role does, in this order:

| Part | Files | Takes effect |
|---|---|---|
| Checks | the releases' cooldown; no home route inside the lab's networks; Debian's `prometheus*` packages absent | stops before any change |
| Releases | `/var/cache/akasha/<name>-<version>.linux-amd64.tar.gz` (SHA-256 checked), unpacked in `/usr/local/lib/akasha/`, linked from `/usr/local/bin` | restart of the service |
| Prometheus | `/etc/akasha/prometheus/{prometheus.yml,rules.yml,akasha-root-ca.crt}`, checked by `promtool`; `rules_test.yml`, run by `promtool test rules` | reload (`SIGHUP`) |
| Alertmanager | `/etc/akasha/alertmanager/alertmanager.yml`, checked by `amtool` | reload (`SIGHUP`) |
| Services | `akasha-prometheus`, `akasha-alertmanager`, `akasha-node-exporter` (`/etc/systemd/system`), data in `/var/lib/akasha-prometheus` and `/var/lib/akasha-alertmanager` | enabled at boot |
| Final checks | both configurations loaded; the pinned versions run; the three programs listen on 127.0.0.1:9090, 9093 and 9100 only | — |

Each unit runs under a user that systemd creates (`DynamicUser`), without capabilities, with the
system read-only. Prometheus keeps 30 days or 20 GB of data (set in `prometheus.yml`; 1 GB is
2^30 bytes there), and its unit sets `MemoryMax`.

## Use

The web interfaces listen on the home node's loopback only. From the work laptop:

```bash
ssh -N -L 9090:127.0.0.1:9090 -L 9093:127.0.0.1:9093 akasha-home
# then http://localhost:9090 (Prometheus) and http://localhost:9093 (Alertmanager)
```

Targets and alerts, from the work laptop:

```bash
ssh -o LogLevel=error akasha-home 'curl -s http://127.0.0.1:9090/api/v1/targets' | python3 -c '
import json, sys, collections
c = collections.Counter((t["labels"]["job"], t["health"]) for t in json.load(sys.stdin)["data"]["activeTargets"])
for (job, health), n in sorted(c.items()): print(f"{job:20} {health:8} {n}")'
ssh -o LogLevel=error akasha-home 'curl -s http://127.0.0.1:9090/api/v1/alerts' \
  | python3 -c 'import json, sys; [print(a["labels"]["alertname"], a["state"]) for a in json.load(sys.stdin)["data"]["alerts"]]'
```

In a healthy lab every target is `up` and only `Watchdog` fires. Until step 7d-1 no alert is sent
anywhere: they are visible in the two web interfaces only.

## Bump a release

Renovate opens a pull request that changes only the version (Prometheus stays on its LTS branch
3.13, supported until 2027-07-31; the next LTS is chosen by hand). Do not merge it as is:

```bash
repo=prometheus/prometheus; v=3.13.6; f=prometheus-$v.linux-amd64.tar.gz   # example
dir=$(mktemp -d) && cd "$dir"
gh release download "v$v" -R "$repo" -p "$f" -p sha256sums.txt
sha256sum -c --ignore-missing sha256sums.txt                     # OK
gh release verify-asset "v$v" "$f" -R "$repo"                    # Prometheus only: attested release
gh api "repos/$repo/releases/tags/v$v" --jq .published_at
```

Alertmanager and the node exporter publish `sha256sums.txt` only: check it, as above, without
`verify-asset`. Then put the tarball's SHA-256 and `published_at` in
`infra/ansible/roles/home_monitoring/defaults/main.yml`. The role refuses a release younger than
six days.

At each Kolla bump, compare Kolla's rendered `prometheus.yml` (jobs, ports, blackbox probes) with
`home_monitoring_lab_jobs` and `home_monitoring_blackbox_targets`.

**Rollback of a version:** revert the change in `defaults/main.yml` and run the role. The older
version is still unpacked in `/usr/local/lib/akasha/`, and the role points the links back to it.
If a run fails after the links changed, run the role again: its last check compares the running
versions with the pinned ones.

## Failure modes

### A lab target is down

- **Symptom:** `TargetDown`, or `LabUnreachable` when no lab target answers (it hides the
  `TargetDown` alerts of the lab).
- **Diagnosis:**
  - `LabUnreachable`: is the link working? On the home node, `tailscale status`, then
    `curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://10.10.0.11:9100/metrics`.
  - One target: is it allowed by a grant of the tailnet policy? Is the exporter's container
    running on the node (`docker ps` there)?
- **Mitigation:** add the missing grant, or restart the exporter on its node.

### The OpenStack exporter fails with an x509 error

- **Diagnosis:** the error on the target in `/api/v1/targets`. Check the certificate on the home
  node:
  `openssl s_client -connect 10.10.0.100:9198 -servername api-int.akasha.internal -CAfile /etc/akasha/prometheus/akasha-root-ca.crt </dev/null | grep 'Verify return code'`.
- **Mitigation:** the certificate must chain to the lab's root CA and name
  `api-int.akasha.internal`; HAProxy must send the intermediate certificate.

### A service does not start or is killed

- **Symptom:** the role's last checks fail, or the web interface does not answer.
- **Diagnosis:** `systemctl status akasha-prometheus` (or the other two), and
  `journalctl -u akasha-prometheus -b`. `Operation not permitted` points to the system call
  filter; `oom-kill` points to `MemoryMax`.
- **Mitigation:** raise `home_monitoring_prometheus_memory_max`, or relax the unit's setting
  named in the error, in a pull request.

## Removal

```bash
# On the home node:
sudo systemctl disable --now akasha-prometheus akasha-alertmanager akasha-node-exporter
sudo rm /etc/systemd/system/akasha-{prometheus,alertmanager,node-exporter}.service
sudo systemctl daemon-reload
sudo rm -r /etc/akasha/prometheus /etc/akasha/alertmanager /usr/local/lib/akasha
sudo rm /usr/local/bin/{prometheus,promtool,alertmanager,amtool,node_exporter}
sudo rm /var/cache/akasha/{prometheus,alertmanager,node_exporter}-*.linux-amd64.tar.gz
sudo rm /var/lib/akasha-prometheus /var/lib/akasha-alertmanager      # links made by systemd
sudo rm -r /var/lib/private/akasha-prometheus /var/lib/private/akasha-alertmanager   # the data
```

## Links

* ADR-0059 (this design), ADR-0058 (the home node), ADR-0022 (cooldown), ADR-0042 (Renovate).
* Runbooks: [home-node.md](home-node.md), [host-tailscale.md](host-tailscale.md).
