# Home node: Prometheus, Alertmanager, the exporters and the alerts

Design: [ADR-0059](../adr/0059-monitoring-at-home.md), and for the alerts, probes and dead man's
switch [ADR-0060](../adr/0060-alerts-by-email-and-external-watch.md). The home node scrapes the lab's exporters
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
* **Alerts (ADR-0060):**
  * a private Discord server of the owner, with a channel for the alerts and a webhook on it
    (channel settings, Integrations, Webhooks);
  * a healthchecks.io check, period 5 min, grace 15 min, notifying the same Discord channel;
  * both, with the address, in `~/akasha-private/home_monitoring.yml` (mode `0600`, edited in a
    terminal, never in the IDE):

    ```yaml
    home_monitoring_discord_webhook_url: <webhook URL of the alerts' channel>
    home_monitoring_deadman_url: <ping URL>
    ```
  * the tailnet grants `icmp:*` to `akasha-host`, with its test;
  * the SSH alias `insa` resolves to `insa`'s tailnet address: the role reads it there.
* **The K3s cluster (ADR-0079):**
  * each VM's floating IP is its `k3s_floating_ip` in `inventories/lab/hosts.yml` (the workers'
    from `tofu output worker_floating_ips` in `l3-k8s`); the role stops if one is missing;
  * the tailnet grants the three addresses `tcp:9100` and the server `tcp:6443`, with their tests;
  * `infra/pki/k3s-server-ca.crt` is the cluster's CA. From the work laptop, the two fingerprints
    must be the same:

    ```bash
    ssh -o LogLevel=error -o BatchMode=yes debian@10.20.0.162 'sudo cat /var/lib/rancher/k3s/server/tls/server-ca.crt' \
      | openssl x509 -noout -fingerprint -sha256
    openssl x509 -in ~/Documents/dev/Projets/akasha/infra/pki/k3s-server-ca.crt -noout -fingerprint -sha256
    ```

## Run the role

```bash
cd infra/ansible
uv run ansible-playbook playbooks/home.yml -K -e "@$HOME/akasha-private/home_monitoring.yml" --tags monitoring --check --diff
uv run ansible-playbook playbooks/home.yml -K -e "@$HOME/akasha-private/home_monitoring.yml" --tags monitoring
uv run ansible-playbook playbooks/home.yml -K -e "@$HOME/akasha-private/home_monitoring.yml" --tags monitoring    # second run: changed=0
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
| Alertmanager | `/etc/akasha/alertmanager/alertmanager.yml` (no secret), checked by `amtool` | reload (`SIGHUP`) |
| Secrets | `/etc/akasha/credstore/alertmanager-{discord-webhook-url,deadman-url}`, `0600` root, never logged; systemd copies them for Alertmanager's unit only (`LoadCredential=`) | restart of Alertmanager |
| Probes | `/etc/akasha/blackbox/blackbox.yml` (checked by `blackbox_exporter --config.check`); `/etc/akasha/prometheus/insa.yml`, `insa`'s address (no diff) | reload (`SIGHUP`) |
| Collectors | the node exporter's `systemd` (akasha units, `tailscaled`, `ssh`, the time service) and `wifi` (labels `ssid`, `bssid`, `mac_address` dropped); the role checks that both succeed | restart of the node exporter |
| Services | `akasha-prometheus`, `akasha-alertmanager`, `akasha-node-exporter`, `akasha-blackbox-exporter` (`/etc/systemd/system`), data in `/var/lib/akasha-prometheus` and `/var/lib/akasha-alertmanager` | enabled at boot |
| Final checks | the configurations loaded; the pinned versions run; the four programs listen on 127.0.0.1:9090, 9093, 9100 and 9115 only | — |

Each unit runs under a user that systemd creates (`DynamicUser`), without capabilities (the
blackbox exporter keeps `CAP_NET_RAW`, for ICMP), with the system read-only. The node exporter
runs as the static user `akasha-node-exp` instead: dbus-daemon refuses dynamic users, which
its systemd collector needs. Prometheus keeps 30 days or 20 GB of data (set in `prometheus.yml`; 1 GB is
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

In a healthy lab every target is `up` and only `Watchdog` fires.

### Alerts and the dead man's switch (ADR-0060)

* Every alert but `Watchdog` goes to the Discord channel, grouped by alert name and site, with a
  reminder every 12 hours and a message when it is resolved.
* `Watchdog` goes to the healthchecks.io check every 5 minutes. When the pings stop for 20
  minutes (the home node, Prometheus, Alertmanager or the home link is dead), healthchecks.io
  posts "down" to the Discord channel, then "up" when they come back. While the home link is
  down, no other message can leave the home node.
* A cause hides its consequences: `InsaUnreachable` hides `LabUnreachable` and the lab's
  `TargetDown`; `LabUnreachable` hides the lab's `TargetDown`.
* OpenBao is not probed: `core`'s firewall admits the bastion only (ADR-0047; open question B22).

Send a test alert, which reaches the channel after `group_wait` (30 s) and resolves after 5 min:

```bash
ssh -o LogLevel=error akasha-home 'amtool --alertmanager.url=http://127.0.0.1:9093 alert add \
  AkashaTestAlert severity=none site=home --annotation=summary="Test of the alert path" --end=$(date -d +5min --rfc-3339=seconds | tr " " T)'
```

Test the dead man's switch. No alert is sent while Alertmanager is stopped; Prometheus keeps
scraping.

```bash
ssh -t -o LogLevel=error akasha-home 'sudo systemctl stop akasha-alertmanager.service; date +%H:%M'
# healthchecks.io posts "down" to the channel 20 minutes after the last ping (period + grace).
ssh -t -o LogLevel=error akasha-home 'sudo systemctl start akasha-alertmanager.service; systemctl is-active akasha-alertmanager.service'
# "up" follows within a minute or two.
```

The probe of `insa`:

```bash
ssh -o LogLevel=error akasha-home 'curl -s "http://127.0.0.1:9090/api/v1/query?query=probe_success%7Bjob%3D%22blackbox_home%22%7D"' \
  | python3 -c 'import json, sys; [print(r["metric"]["probe"], r["value"][1]) for r in json.load(sys.stdin)["data"]["result"]]'
# insa 1
```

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

Alertmanager, the node exporter and the blackbox exporter publish `sha256sums.txt` only: check it, as above, without
`verify-asset`. Then put the tarball's SHA-256 and `published_at` in
`infra/ansible/roles/home_monitoring/defaults/main.yml`. The role refuses a release younger than
six days.

At each Kolla bump, compare Kolla's rendered `prometheus.yml` (jobs, ports, blackbox probes) with
`home_monitoring_lab_jobs` and `home_monitoring_blackbox_targets`.

**The webhook or the ping URL changes** (a new webhook, a deleted channel, a new check): edit `~/akasha-private/home_monitoring.yml` and run the role. It rewrites the
secret and restarts Alertmanager, since systemd hands the files over at the unit's start.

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

### No message reaches Discord

- **Symptom:** a test alert does not arrive, or healthchecks.io reports "down" while the home node
  answers.
- **Diagnosis:**
  - `sudo journalctl -u akasha-alertmanager -b | grep -i -E 'notify|discord|webhook' | tail`;
  - `404` or `401` from Discord: the webhook was deleted or its URL is wrong;
  - `429`: Discord's rate limit (a burst of alerts); Alertmanager retries;
  - `could not read /run/credentials/...`: the secret file is missing; run the role.
- **Mitigation:** a new webhook in `~/akasha-private/home_monitoring.yml`, then the role.

### A probe fails

- **`InsaUnreachable`** while the home node reaches the Internet: `insa` is down or its tailscaled
  is. The work laptop's `ping` to `insa` and `tailscale status` tell which.
- **`InsaUnreachable` while the work laptop reaches both `insa` and the home node** (2026-12-17 to
  18, 10 hours): the home node sends to a Tailscale relay that `insa` has left. Bug
  [tailscale#22379](https://github.com/tailscale/tailscale/issues/22379), fixed in 1.106.0.
  - **Diagnosis**, on the home node: `tailscale status` shows `insa` on another relay than the
    laptop does, with `tx` but `rx 0`;
    `sudo journalctl -u tailscaled --since -10min | grep -c 'does not know about peer'` counts
    hundreds of lines.
  - **Mitigation:** restart the home node's tailscaled. Over SSH the session drops for a few
    seconds, so start it detached, when someone can reach the keyboard if it does not come back:
    `ssh -t akasha-home 'sudo systemd-run --on-active=3 systemctl restart tailscaled'`.
    The laptop can have the same fault towards `insa`: `sudo systemctl restart tailscaled` there.
  - The OpenStack exporter, scraped every 5 minutes, comes back last.

- **`K3sApiDown`** while the lab's other targets answer: the server VM or K3s is down, or the
  probe's check fails. From the work laptop, the probe's own request:

  ```bash
  curl -sS -o /dev/null -w 'readyz: %{http_code}\n' --cacert ~/Documents/dev/Projets/akasha/infra/pki/k3s-server-ca.crt \
    --resolve k8s.akasha.internal:6443:10.20.0.162 https://k8s.akasha.internal:6443/readyz   # 401 = the API answers
  ```

  - **`readyz: 401`** from the laptop but the alert stays: the tailnet's grant of `tcp:6443` to
    the home node is missing.
  - **A certificate error:** the cluster was made from scratch and has a new CA (a restore keeps
    it). Replace `infra/pki/k3s-server-ca.crt` (fingerprints above) in a pull request, then run
    the role.
  - **No answer:** the server VM or `k3s.service` (runbook [k3s.md](k3s.md)).
  - The probe never proves that the API is ready: K3s refuses anonymous requests before it checks
    readiness, so a 401 is the best answer the home node gets without a token.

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
sudo systemctl disable --now akasha-prometheus akasha-alertmanager akasha-node-exporter akasha-blackbox-exporter
sudo rm /etc/systemd/system/akasha-{prometheus,alertmanager,node-exporter,blackbox-exporter}.service
sudo systemctl daemon-reload
sudo rm -r /etc/akasha/prometheus /etc/akasha/alertmanager /etc/akasha/blackbox /etc/akasha/credstore /usr/local/lib/akasha
sudo rm /usr/local/bin/{prometheus,promtool,alertmanager,amtool,node_exporter,blackbox_exporter}
sudo rm /var/cache/akasha/{prometheus,alertmanager,node_exporter,blackbox_exporter}-*.linux-amd64.tar.gz
sudo rm /var/lib/akasha-prometheus /var/lib/akasha-alertmanager      # links made by systemd
sudo rm -r /var/lib/private/akasha-prometheus /var/lib/private/akasha-alertmanager   # the data
sudo userdel akasha-node-exp
```

## Links

* ADR-0059 (this design), ADR-0060 (alerts, probes, dead man's switch), ADR-0058 (the home node), ADR-0022 (cooldown), ADR-0042 (Renovate).
* Runbooks: [home-node.md](home-node.md), [host-tailscale.md](host-tailscale.md).
