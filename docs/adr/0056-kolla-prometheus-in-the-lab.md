---
status: accepted
date: 2026-11-29
decision-makers: dhuy21
---

# Kolla's Prometheus in the lab: Alertmanager inside only, 7 days, a slower OpenStack exporter

## Context and Problem Statement

ADR-0015 keeps OpenStack's metrics on the controller with Kolla's Prometheus (off by
default, enabled explicitly, 7-day retention), and ADR-0054 left it off until the memory was
measured. ADR-0055 measured it: about 1.3 GiB is left on `os-ctl01` above its 1 GiB floor for
P2 step 7, and the reserve of each compute keeps about 350 MiB for drift. RAM on `os-ctl01`
grows in steps with activity (ADR-0055 Implementation), and step 6 had to measure it by hand.
Step 7b turns Prometheus on; how, and with which settings?

What `enable_prometheus: true` deploys with this inventory (VERIFIED, Kolla-Ansible
`stable/2026.1` at the pinned commit: `group_vars/all/prometheus.yml`, the roles `prometheus`
and `prometheus-node-exporters`, `infra/kolla/multinode`):
* on `os-ctl01` (groups `monitoring`, `control`, `network`), nine containers: the Prometheus
  server, Alertmanager, and the node, cAdvisor, mysqld, memcached, OpenStack, blackbox and
  OpenStack network exporters;
* on each compute, four: the node, cAdvisor, libvirt and OpenStack network exporters;
* changes in services that already run, which export through built-in endpoints:
  * HAProxy: its `/metrics` endpoint (`haproxy_main.cfg.j2`), and frontends for Prometheus
    (9091) and Alertmanager (9093);
  * ProxySQL: `restapi_enabled` (port 6070, `proxysql.yaml.j2`);
  * RabbitMQ: the `rabbitmq_prometheus` plugin (`rabbitmq_enable_prometheus_plugin`);
  * `cron` (log rotation), and a MariaDB user `prometheus` for the mysqld exporter.

Kolla's defaults that matter here (VERIFIED, same files):
* Prometheus is reachable on the internal VIP only (`enable_prometheus_server_external:
  false`), through HAProxy with TLS (ADR-0053) and basic auth (`admin`,
  `prometheus_password`).
* Alertmanager is also published on the external VIP (`enable_prometheus_alertmanager_external`
  follows `enable_prometheus_alertmanager`).
* Alertmanager has one receiver with no destination, so alerts go nowhere. Alert rules are read
  from `config/prometheus/*.rules`, and only when Alertmanager is enabled.
* Prometheus scrapes every 60 s. The OpenStack exporter gets its own `scrape_interval`
  (`prometheus_openstack_exporter_interval`) and a 45 s timeout. Each scrape calls the APIs of
  every service, and each API runs one worker (ADR-0054).
* `prometheus_cmdline_extras` is appended to the server's command line. Without a flag,
  Prometheus keeps 15 days.
* cAdvisor already runs with `--docker_only` and a list of disabled metric groups (`percpu`,
  `tcp`, `process` and others).
* Grafana is off (`enable_grafana: false`).
* Kolla's passwords template has 107 keys, the Prometheus ones included. All 107 are already
  in OpenBao (ADR-0052), so nothing is added there.

The exporters listen without authentication on the nodes' API addresses (10.10.0.0/24).

## Decision Drivers

* See `os-ctl01`'s memory continuously, against its 1 GiB floor (ADR-0055).
* Stay within the budget: the lowest `MemAvailable` on `os-ctl01` at least 1 GiB, and each
  compute's own use (`MemTotal − MemAvailable −` the instances' RSS) at most 1950 MiB once the
  exporters run (the owner's limit, 2026-11-29).
* Publish nothing that is not needed.
* Stay on Kolla's supported path.

## Considered Options

* **Alertmanager:**
  * **on now, on the internal VIP only**;
  * on now, with Kolla's default (both VIPs);
  * off until step 7d.
* **Retention:**
  * **7 days with a 5 GB cap**;
  * 7 days with no cap;
  * 3 days.
* **The OpenStack exporter's interval:**
  * **300 s**;
  * Kolla's 60 s.
* **How to deploy:**
  * **`kolla-ansible deploy` without tags**;
  * `deploy` with tags (`prometheus,loadbalancer,rabbitmq,cron`).

## Decision Outcome

Chosen by the owner on 2026-11-29 (the options in bold), in `infra/kolla/globals.d/`:
* `enable_prometheus: true`; Grafana stays off.
* **Alertmanager on, internal VIP only:** `enable_prometheus_alertmanager_external: false`. It
  has no receiver yet. Step 7d adds the alert rules, the Watchdog and the receivers with the
  external watcher (open questions B20 and C3).
* **Retention:** `prometheus_cmdline_extras: "--storage.tsdb.retention.time=7d
  --storage.tsdb.retention.size=5GB"`. The cap keeps the disk of `os-ctl01` safe if the number
  of series grows. Retention changes the disk, not the memory: the memory follows the number
  of series.
* **`prometheus_openstack_exporter_interval: 300s`**: OpenStack's resources change slowly, and
  a call to every API each minute costs single-worker services.
* **Deployment:** `kolla-ansible deploy` without tags, Kolla's path for a new service. It runs
  every role but restarts only the containers whose configuration changed; the handlers that
  run are checked. A tag list could miss a dependency.
* **The budget,** ESTIMATED (no figure measured yet):
  * `os-ctl01`: 0.3 to 0.7 GiB in all, most of it the Prometheus server;
  * each compute: 70 to 120 MiB, so about 1850 MiB of its own use, below the 1950 MiB limit.

  Above either limit, step 7b stops and the owner chooses (for example cAdvisor off on the
  computes, a higher reserve, or the server moved to the external watcher's machine, B20).

### Consequences

* Good, because `os-ctl01`'s memory, the containers and the APIs are watched continuously, not
  only during a measurement.
* Good, because nothing new is published on the external VIP.
* Good, because the disk of `os-ctl01` cannot fill with metrics.
* Bad, because HAProxy, ProxySQL and probably RabbitMQ restart during the deployment, so the
  APIs may fail for some seconds (INFERRED). Instances keep running.
* Bad, because alerts reach no one until step 7d.
* Bad, because the exporters add listening ports without authentication on 10.10.0.0/24 until
  the nodes' firewall (open question B18).
* Bad, because the computes give some of their reserve to the exporters.
* Neutral: OpenStack resource metrics are up to 5 minutes old.
* Neutral: the images come from `quay.io/openstack.kolla`, like the others (open question B17).

### Confirmation

Step 7b, after `deploy`:
* `failed=0`; the handlers that ran are those of the new containers and of HAProxy, ProxySQL,
  RabbitMQ and `cron`, nothing else;
* the new containers run and are healthy: nine on `os-ctl01`, four on each compute;
* every target `up` in Prometheus' API, through the internal VIP, with basic auth;
* without credentials, the API answers 401;
* nothing listens on the external VIP's ports 9091 and 9093;
* memory, once one instance has booted on each compute: the lowest `MemAvailable` on
  `os-ctl01` at least 1 GiB, each compute's own use at most 1950 MiB; measured again some hours
  later, when Prometheus' head block has grown.

### Implementation (2026-11-30): step 7b

* **Images:** `kolla-ansible pull -t prometheus`, not a full `pull`, which would also bring the
  images rebuilt since under the same tags. Then the prechecks: `failed=0`. The nodes' digests
  before and after differ by 17 new images only, nine on `os-ctl01` and four on each compute;
  no image already there changed. Tag `2026.1-debian-trixie`:

  | Image | Digest |
  |---|---|
  | `prometheus-alertmanager` | `sha256:94717fbe0f22bc15b135b47cae6003a57414ab0e9b7191b1f49fc1247d959c72` |
  | `prometheus-blackbox-exporter` | `sha256:9b8caf3a12ca8548933f78a6e8f2ea9cde03da7191794d0abc0869d1c7684804` |
  | `prometheus-cadvisor` | `sha256:4db14dae36d688236dd1aee81fe5e1b4b15d156a12216f159cd978f57ac0b29d` |
  | `prometheus-libvirt-exporter` | `sha256:acde573da7b55c8fdb57420323c5879172317b1caa232ed2235a7c92aed7316e` |
  | `prometheus-memcached-exporter` | `sha256:577292376562d97e0e4f7c10ce11e8c101c469c7e085c348ec7c7275b9f0ad55` |
  | `prometheus-mysqld-exporter` | `sha256:98b67a662b22a546c86a810d3b819bdc8b072ca88ab265082c76abedc5a001a8` |
  | `prometheus-node-exporter` | `sha256:5d1a3370ba04b5593ec2c7985f60142349e06f0453c2324d3faaf999a3435b2f` |
  | `prometheus-openstack-exporter` | `sha256:adf56e4ee510cd306c3b98440d7883e1ef761102556778c9b211d88dfd8e7100` |
  | `prometheus-openstack-network-exporter` | `sha256:534bd221b692ad02e6027478b8ca2ea7293f2a33c5365ffeb448d7a86020be3d` |
  | `prometheus-server` | `sha256:bf834157ae7a4fd3cb3853604bec5a4e5d4409ca60dfbed03f260cc09ab1daf0` |

* **`deploy`** without tags: 16 minutes, `failed=0`, no `fatal`. The handlers that ran: the ten
  new containers, HAProxy and ProxySQL (the stop and start sequence of the role
  `loadbalancer`), RabbitMQ and `cron`. Neither `keepalived` nor any OpenStack service
  restarted. A minute later the compute services, the six agents and the volume services were
  up.
* **Checks:**
  * 13 jobs, every target `up` through the internal VIP with basic auth: `alertmanager`,
    `blackbox_exporter` (15 targets, one for each API endpoint), `cadvisor` (3), `haproxy`,
    `libvirt_exporter` (2), `memcached`, `mysqld`, `network_exporter` (3), `node` (3),
    `openstack_exporter`, `prometheus`, `proxysql`, `rabbitmq`;
  * 401 without credentials; Alertmanager answers 200 on the internal VIP; ports 9091 and 9093
    closed on the external VIP;
  * nine containers on `os-ctl01` and four on each compute, running, none restarted. Kolla
    gives them no Docker health check (VERIFIED: no `healthcheck` in the roles' defaults), so
    "healthy" in the Confirmation reads: running, never restarted, target `up`.
* **Memory:** see Updates (2026-11-30). The lowest `MemAvailable` on `os-ctl01` is 1836 MiB,
  above the 1 GiB floor; the computes' own use, 1934 to 1975 MiB with one instance, is
  accepted by the owner.
* **cAdvisor without `disk` and `diskIO`** (Updates), applied with `reconfigure -t prometheus`
  (1 minute, `failed=0`):
  * cAdvisor v0.56.2. Its `/metrics` has no `container_fs_*` line any more; the
    `container_memory_*` series remain (45 on `os-ctl01`, 15 on each compute);
  * five hours later its cgroup held 14 to 19 MiB of anonymous memory and no slab;
  * on `os-ctl01`, `SReclaimable` fell from 1555 to 1326 MiB as the kernel reclaimed the old
    cache. The computes' own use without instances is 1918 to 1929 MiB: the change saved
    little there, as expected;
  * the old `container_fs_*` series stayed visible in queries for five minutes: cAdvisor
    exports its samples with timestamps, and Prometheus writes no staleness marker for those
    (VERIFIED: `track_timestamps_staleness`, false by default);
  * the node exporter restarted too. Which task changed is not known: the log was on the
    tmpfs and `clean` removed it. The runbook now lists the changed tasks before `clean`.
* **Not identified:** since the exporters run, each compute has lost about 170 MiB of
  `MemAvailable` beyond what their containers hold.

## Updates

* 2026-11-30, from the measurements of step 7b, with the owner's choice:
  * **Measured** with one CirrOS instance on each compute (06:46 to 09:50 UTC), by hand and
    from Prometheus' own data:
    * `os-ctl01`: lowest `MemAvailable` **1836 MiB** (2593 before the deployment). It dips by
      about 100 MiB every two hours, around Prometheus' head compaction (INFERRED). Prometheus
      costs about 0.75 GiB there, above the 0.3 to 0.7 GiB estimated. The server held about
      24 300 series and 90 to 112 MiB of RSS.
    * each compute: own use **1934 to 1975 MiB**, flat from 07:00 to 09:30 UTC (`MemAvailable`
      within 20 MiB). Without instances, `MemAvailable` fell by 213 and 245 MiB between 05:01
      (before the deployment) and 06:00, against 70 to 120 MiB estimated for the exporters.
      `docker stats` explains about 90 MiB of it; the rest is not identified.
  * **cAdvisor's large figure is the kernel's cache.** `docker stats` shows 1.4 GiB for
    cAdvisor on `os-ctl01` and 397 MiB on each compute, but its cgroup holds 20 MiB of
    anonymous memory; the rest is `slab_reclaimable` (1311 and 369 MiB). With the metric
    `disk`, cAdvisor walks each container's directories every minute (VERIFIED: cAdvisor
    `lib/container/docker/handler.go` and `lib/container/common/fsHandler.go`,
    `DefaultPeriod = time.Minute`), and the kernel keeps the entries it read in its cache.
    `MemAvailable` counts that cache as available, less at most the low watermark (VERIFIED:
    `si_mem_available`, Linux 6.12 `mm/show_mem.c`), so the VMs do not see it as used. On
    `insa` it sits in the QEMU process's memory, which free page reporting returns only in
    part (ADR-0030).
  * **The owner chose:**
    * to keep cAdvisor, with its metrics `disk` and `diskIO` disabled:
      `prometheus_cadvisor_cmdline_extras` is Kolla's value plus those two names (VERIFIED in
      cAdvisor `lib/container/factory.go`). Lost: the disk usage and I/O of each container; the
      node exporter keeps them per filesystem and per device. The override is compared with
      Kolla's default at each Kolla bump;
    * to accept each compute's own use at about 1950 MiB (within 25 MiB) and to keep
      `reserved_host_memory_mb` at 2304 (ADR-0055).
  * **Octavia (step 7c):** the room left on `os-ctl01` is 1836 − 1024 ≈ 0.8 GiB, against 550 to
    750 MiB estimated for Octavia. Step 7c settles this before deploying it.

## More Information

* Kolla-Ansible's source at the pinned commit: `ansible/group_vars/all/prometheus.yml`,
  `roles/prometheus/{defaults/main.yml,tasks/config.yml,templates/prometheus.yml.j2,templates/prometheus-alertmanager.yml.j2}`,
  `roles/prometheus-node-exporters/defaults/main.yml`,
  `roles/loadbalancer/templates/{haproxy/haproxy_main.cfg.j2,proxysql/proxysql.yaml.j2}`,
  `roles/rabbitmq/defaults/main.yml`, `etc/kolla/passwords.yml`.
* Research: [research/03](../research/03-kolla-2026.1-findings.md).
* Related: ADR-0015, ADR-0052, ADR-0053, ADR-0054, ADR-0055; open questions B17, B18, B20, C3.
