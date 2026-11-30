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
