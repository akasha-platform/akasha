---
status: accepted
date: 2026-12-03
decision-makers: dhuy21
---

# Prometheus' server and Alertmanager on the home node, from pinned upstream releases

## Context and Problem Statement

After Octavia, `os-ctl01` keeps about 230 MiB above its 1 GiB floor, and Kolla's Prometheus server
takes about 0.75 GiB of it (ADR-0056, ADR-0057 Updates). The owner chose to move Prometheus'
server and Alertmanager to the home node (ADR-0058), which is now prepared. This is open question
B20, step 2. How do they run there, and what happens to Kolla's?

What Kolla does (VERIFIED, Kolla-Ansible `stable/2026.1` at the pinned commit):
* **The exporters stay without the server.** `enable_prometheus_server` and
  `enable_prometheus_alertmanager` turn off the server and Alertmanager only. The exporters follow
  `enable_prometheus` (`group_vars/all/prometheus.yml`).
* **Kolla removes nothing it turns off.**
  * The role `haproxy-config` writes a service's file only while the service is enabled, and never
    deletes it.
  * Nothing removes a disabled service's container or volume.
  * The containers `prometheus_server` and `prometheus_alertmanager`, their volumes, and HAProxy's
    frontends on 9091 and 9093 stay until they are removed by hand.
* **The scrape configuration goes too.** Kolla renders `prometheus.yml` (static targets from its
  inventory) only for its own server.
* **Kolla 2026.1's images carry Prometheus 3.5.5 and Alertmanager 0.31.1**
  (`kolla/common/sources.py`): the upstream tarballs, pinned by version and SHA-256. The 3.5 LTS
  line ended on 2026-07-31.

The targets, all on the management network:
* on `os-ctl01` (10.10.0.11):
  * node 9100, cAdvisor 18080, network exporter 1981;
  * mysqld 9104, memcached 9150, HAProxy 9101, RabbitMQ 15692, ProxySQL 6070;
  * the blackbox exporter 9115;
* on each compute (10.10.0.21, 10.10.0.22): node 9100, cAdvisor 18080, libvirt 9177, network
  exporter 1981;
* the OpenStack exporter through HAProxy on the internal VIP, `https://10.10.0.100:9198`, with the
  lab's CA and the name `api-int.akasha.internal`.

The home node reaches them through `insa`'s subnet routes:
* `insa`'s firewall forwards `tailscale0` to the lab;
* the router accepts the tailnet's traffic, which `insa` masquerades;
* the OpenStack nodes have no firewall yet (open question B18).

What is missing: grants from `tag:akasha-home` to these addresses and ports, and
`--accept-routes` on the home node.

How Prometheus is installed elsewhere (VERIFIED, 2026-12-03):
* **Upstream** publishes precompiled binaries with a `sha256sums.txt`
  (https://prometheus.io/docs/prometheus/latest/installation/). Prometheus' releases are GitHub
  immutable releases with a release attestation (`gh release verify-asset`); Alertmanager's have a
  checksum only.
* **Debian 12** packages Prometheus 2.42 and Alertmanager 0.25, without a backport. Go packages
  get limited security support (bookworm release notes §5.2.1.2).
* **The collection `prometheus.prometheus`** (0.31.0, 2026-11-28) installs the upstream binaries.
  It checks them against `sha256sums.txt` downloaded at run time from the same release, so the hash
  is not pinned. Alertmanager listens on `0.0.0.0` by default.
* **Release cycle:** a minor release every six weeks. 3.13 is the LTS line, supported until
  2027-07-31, with fixes for severe issues only (https://prometheus.io/docs/introduction/release-cycle/).

Upstream's advice on where to scrape (VERIFIED, Brian Brazil, Robust Perception, 2015 and 2019):
* a Prometheus scrapes what shares its failure domain, so that WAN links stay off the critical
  path of monitoring;
* crossing domains is for meta-monitoring and federation;
* an always-firing alert to an external heartbeat shows when monitoring itself is down.

## Decision Drivers

* `os-ctl01` gets its memory back, and soon.
* The supply chain rules of ADR-0022: pinned versions and hashes, a 6-day cooldown, Renovate.
* `insa` is the school's (ADR-0027): nothing is added there unless needed.
* Nothing new listens on the home network (ADR-0058).
* A lost link must not look like a lost lab.

## Considered Options

* **Where to scrape:**
  * **from the home node, across the tailnet;**
  * a Prometheus agent on `insa`, in the lab's failure domain, which remote-writes to the home
    node and buffers up to two hours when the link is down;
  * keep the server in the lab and save memory elsewhere.
* **Installation:**
  * **a role of this repository, with upstream binaries pinned by version, SHA-256 and
    publication time;**
  * the collection `prometheus.prometheus`;
  * Debian's packages;
  * a container runtime.
* **Prometheus' line:**
  * **the LTS line, 3.13;**
  * the latest minor release (3.16).
* **Targets:**
  * **a template rendered from the Ansible inventory and checked by `promtool`;**
  * a copy of the file Kolla renders.
* **History:**
  * **start empty;**
  * copy Kolla's TSDB.
* **Retention:**
  * **30 days and at most 20 GB;**
  * 7 days and 5 GB (ADR-0015);
  * 15 days and 10 GB.
* **The home node's own metrics:**
  * **a node exporter on 127.0.0.1;**
  * none.
* **Alerts:**
  * **basic rules now, the receiver with the external watcher (step 7d-1, open question C3);**
  * rules and receiver now;
  * no rules yet.

## Decision Outcome

Chosen by the owner on 2026-12-03 (the options in bold).

* **On the home node,** a role installs three upstream releases:
  * Prometheus 3.13.x (LTS);
  * Alertmanager 0.35.x;
  * the node exporter.

  Each is pinned by version, SHA-256 and the GitHub release's `published_at`. The role refuses a
  release younger than the cooldown, as for OpenBao (ADR-0039). Renovate proposes bumps; for
  Prometheus, a bump also checks the release's attestation. Each program runs:
  * as its own user;
  * under a hardened systemd unit (no capabilities, a read-only system, private devices and
    temporary files);
  * listening on 127.0.0.1 only (9090, 9093, 9100). Alertmanager's cluster port is off. The owner
    reaches the web interfaces through `ssh -L`.

  Prometheus' unit sets `MemoryMax`, which Prometheus' default `--auto-gomemlimit` follows.
* **Prometheus' configuration:**
  * jobs and intervals as Kolla's: 60 s, and 300 s with a 45 s timeout for the OpenStack exporter;
  * targets rendered from the inventory group `openstack_nodes` and Kolla's ports;
  * the blackbox exporter's probe list copied from Kolla's rendered configuration, and compared at
    each Kolla bump;
  * the OpenStack exporter reached over HTTPS with the lab's root CA;
  * the home node's own Prometheus, Alertmanager and node exporter;
  * every file checked by `promtool` before it replaces the old one; a reload by `SIGHUP`;
  * retention of 30 days or 20 GB, whichever comes first. This supersedes ADR-0015's 7 days for
    the lab's metrics, which now live on the home node's disk.
* **Alerts:**
  * rules:
    * `Watchdog`, always firing;
    * `LabUnreachable`, when no lab target answers for 3 minutes;
    * `TargetDown`, when a target is down for 5 minutes, inhibited by `LabUnreachable`;
    * `ControllerMemoryLow`, when `os-ctl01`'s `MemAvailable` is below 1 GiB for 10 minutes
      (ADR-0055);
    * `DiskSpaceLow`, below 10 % free on any node, the home node included;
  * Alertmanager routes everything to a receiver without notifications until step 7d-1 decides
    where alerts go (open question C3);
  * the alerts are visible in the web interfaces.
* **Tailnet:**
  * a grant from `tag:akasha-home` to each address and port above, and nothing else;
  * the policy tests:
    * those are accepted;
    * SSH to the lab and the owner's devices stay denied;
    * the earlier test that denied `10.10.0.11:9100` changes accordingly;
  * the owner runs `tailscale set --accept-routes` on the home node (the tag is kept);
  * the role stops if the home network overlaps 10.10.0.0/24 or 10.20.0.0/24.
* **Kolla:**
  * `enable_prometheus_server: false` and `enable_prometheus_alertmanager: false`;
  * only after the home node has scraped every target for some hours;
  * then, as its own confirmed step, the containers `prometheus_server` and
    `prometheus_alertmanager`, their volumes and HAProxy's two files are removed by hand, and
    HAProxy is restarted;
  * the history in Kolla's volume is dropped.

### Consequences

* Good, because about 0.75 GiB or more comes back to `os-ctl01`.
* Good, because the monitoring leaves the failure domain it watches. The external watcher of step
  7d-1 completes it.
* Good, because the versions are supported upstream releases, pinned and checked like the rest of
  the repository, and the alerts start with rules.
* Bad, because scraping crosses the home Wi-Fi, Tailscale, `insa` and the router, against
  upstream's advice:
  * a broken link leaves gaps in the data;
  * it raises `LabUnreachable` instead of one alert per target.

  The agent on `insa` is the way to remove the gaps if they matter.
* Bad, because until step 7d-1 no alert reaches anyone.
* Bad, because the seven days of history in Kolla's Prometheus are dropped.
* Neutral: the exporters stay Kolla's, and so does the list of what they export.

### Confirmation

* `promtool` accepts the configuration and the rules; the role's second run reports `changed=0`.
* Every target is up on the home node; `Watchdog` fires and nothing else does in a healthy lab.
* `ss` on the home node shows Prometheus, Alertmanager and the node exporter on 127.0.0.1 only.
* The tailnet policy's tests pass.
* After the removal on `os-ctl01`:
  * the two containers and their volumes are gone;
  * HAProxy has no frontend on 9091 or 9093;
  * the exporters are untouched;
  * the lowest `MemAvailable` is measured again.

## More Information

* Kolla-Ansible at the pinned commit:
  * `ansible/group_vars/all/prometheus.yml`;
  * `ansible/roles/prometheus/{defaults/main.yml,templates/prometheus.yml.j2}`;
  * `ansible/roles/haproxy-config/tasks/main.yml`;
  * `ansible/inventory/multinode`.
* Kolla: `kolla/common/sources.py` (`stable/2026.1`).
* Prometheus:
  * https://prometheus.io/docs/prometheus/latest/installation/;
  * https://prometheus.io/docs/introduction/release-cycle/;
  * https://prometheus.io/docs/practices/alerting/;
  * https://prometheus.io/docs/prometheus/latest/prometheus_agent/.
* Robust Perception:
  * https://www.robustperception.io/dont-cross-the-screams-monitoring-across-failure-domains;
  * https://www.robustperception.io/scaling-and-federating-prometheus/.
* Related: ADR-0015, ADR-0022, ADR-0027, ADR-0039, ADR-0055, ADR-0056, ADR-0057, ADR-0058; open
  questions B18, B20, C3.
