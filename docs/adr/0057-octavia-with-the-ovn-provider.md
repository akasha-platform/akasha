---
status: accepted
date: 2026-11-30
decision-makers: dhuy21
---

# Octavia with the OVN provider only, Kolla's five containers, checked with a real load balancer

## Context and Problem Statement

ADR-0006 and ADR-0010 chose Octavia with the OVN provider for the load balancers of P4: the
OpenStack cloud controller manager (OCCM) creates one for each Kubernetes `Service` of type
`LoadBalancer`, and ADR-0017 puts one in front of Traefik. ADR-0006 also said to measure the
controller first and to defer Octavia if the memory runs short. P2 step 7b measured
`os-ctl01` with Kolla's Prometheus: the lowest `MemAvailable` is 1836 MiB, so about 812 MiB is
left above the owner's 1 GiB floor (ADR-0055, ADR-0056 Updates). Step 7c turns Octavia on;
how?

What `enable_octavia: true` does with this inventory (VERIFIED, Kolla-Ansible
`stable/2026.1` at the pinned commit: `group_vars/all/octavia.yml`, the role `octavia`,
`infra/kolla/multinode`):
* five containers on `os-ctl01`, whose groups are children of `octavia` (`control`):
  * `octavia_api`, which loads the provider drivers;
  * `octavia_driver_agent`, on with ML2/OVN, which follows OVN's events and updates the load
    balancers' status;
  * `octavia_worker`, `octavia_health_manager` (amphorae's heartbeats on UDP 5555) and
    `octavia_housekeeping` (old amphorae, amphorae's certificates, and the removal from the
    database of load balancers deleted more than a week ago; VERIFIED in Octavia's
    `controller/housekeeping/house_keeping.py`). These three serve the amphora provider;
* in Keystone: the service, its endpoints on both VIPs, the user `octavia` and the roles
  `load-balancer_*`; in MariaDB: the databases `octavia` and `octavia_persistence` and their
  users;
* changes in services that already run:
  * HAProxy: frontends for the API (9876) on the internal and the external VIP;
  * Kolla's Prometheus: the blackbox exporter probes Octavia's endpoints, and the OpenStack
    exporter stops passing `--disable-service.load-balancer`;
  * `cron`: log rotation for Octavia.
* the passwords: Octavia's five keys are among the 107 already in OpenBao (ADR-0052).

With `octavia_provider_drivers: "ovn:OVN provider"` and `octavia_provider_agents: "ovn"`
(Kolla's documented settings for the OVN provider), the amphora-only parts switch off on their
own: the certificate checks, `octavia_auto_configure` (the amphorae's network, flavor and
key) and the jobboard (VERIFIED). The three amphora-only containers still run, because their
groups are not empty.

The OVN provider's limits (VERIFIED: ovn-octavia-provider's `admin/driver.rst`; OCCM's
`using-openstack-cloud-controller-manager.md`): TCP, UDP and SCTP only; the algorithms
`SOURCE_IP_PORT` and `SOURCE_IP` only; health monitors for TCP and UDP-CONNECT; no flavors and
no failover, since the load balancer is OVN flows on every chassis, not a VM. OCCM needs
`lb-provider=ovn` and `lb-method=SOURCE_IP_PORT` (P4).

## Decision Drivers

* `os-ctl01` keeps at least 1 GiB of `MemAvailable` at its lowest (ADR-0055).
* Stay on Kolla's supported path.
* Prove that a load balancer works before P4 depends on it.

## Considered Options

* **Containers on `os-ctl01`:**
  * the API and the driver agent only (the three amphora-only groups left empty in the
    inventory), about 250 to 380 MiB (ESTIMATED);
  * the API, the driver agent and housekeeping;
  * **Kolla's five containers**, about 550 to 750 MiB (ESTIMATED: five Python services with
    one worker each, from the sizes measured for the other services).
* **Checks:**
  * **a real load balancer between two CirrOS instances**;
  * the API only.
* **Second measurement:**
  * **about 30 minutes after the first**;
  * some hours later.

## Decision Outcome

Chosen by the owner on 2026-11-30 (the options in bold), in `infra/kolla/globals.d/`:
* `enable_octavia: true`, `octavia_provider_drivers: "ovn:OVN provider"`,
  `octavia_provider_agents: "ovn"`. Kolla's inventory groups stay as they are: the five
  containers run, the three amphora-only ones idle.
* **Deployment:** like ADR-0056: `kolla-ansible pull -t octavia`, the prechecks, then
  `kolla-ansible deploy` without tags; the handlers that run are checked.
* **The budget,** ESTIMATED: 550 to 750 MiB on `os-ctl01`, against about 812 MiB of room.
  Below the 1 GiB floor, step 7c stops and the owner chooses (for example the three
  amphora-only containers off, the VNC console off, Prometheus' server moved off `os-ctl01`
  (open question B20), or Octavia removed).

### Consequences

* Good, because P4's load balancers exist and are tested before Kubernetes depends on them.
* Good, because Kolla's supported layout is kept.
* Good, because a load balancer costs no instance memory on the computes.
* Bad, because three containers run for nothing and take memory on the controller, whose room
  becomes small: about 60 to 260 MiB above the floor (ESTIMATED), before any drift.
* Bad, because HAProxy restarts during the deployment, so the APIs may fail for some seconds
  (as in step 7b).
* Bad, because the health manager listens on UDP 5555 on `os-ctl01`'s API address until the
  nodes' firewall (open question B18).
* Neutral: L4 only; TLS ends at Traefik (ADR-0017).
* Neutral: the API is published on the external VIP like the other APIs (ADR-0053); OCCM needs
  it in P4.

### Confirmation

Step 7c, after `deploy`:
* `failed=0`; the handlers that ran are those of the new containers and of HAProxy, `cron`,
  Prometheus' server and the OpenStack exporter, nothing else;
* the five containers run, none restarted; the four with a Docker health check are healthy
  (Kolla gives none to the driver agent, VERIFIED in the role's defaults);
* `openstack loadbalancer provider list` shows `ovn` only;
* a load balancer with the OVN provider between two CirrOS instances, one on each compute: a
  TCP listener on port 22, a pool with `SOURCE_IP_PORT`, a TCP health monitor and a floating
  IP. Connections through it reach both instances; a stopped member goes to `ERROR` and
  connections still succeed; everything is deleted afterwards;
* memory: the lowest `MemAvailable` on `os-ctl01` at least 1 GiB right after the test and
  about 30 minutes later.

### Implementation (2026-11-30): step 7c

* **Images:** `kolla-ansible pull -t octavia` on `os-ctl01` only, then the prechecks:
  `failed=0`. The nodes' digests before and after differ by five new images only; no image
  already there changed. Tag `2026.1-debian-trixie`:

  | Image | Digest |
  |---|---|
  | `octavia-api` | `sha256:c73dbc92ac6e19393860bfcf1190763b13eac7f47fdb330c6d663b1ad34d79ea` |
  | `octavia-driver-agent` | `sha256:e23122a15edc6a67019666c7456af1ef9eb406455d4550cd3f1f044ad13fb84f` |
  | `octavia-health-manager` | `sha256:798adc5eaba58a562ef32eefaf01b442d68632360c5ae00acab59996e016cf3f` |
  | `octavia-housekeeping` | `sha256:c925d6c947f2329dfbe4489dd0440e5ab4a8fdb449e6d14979cd27c85c61bb84` |
  | `octavia-worker` | `sha256:47934f07d23ac98628a2c110dc071f1966c407d6006dbdc020edcbc018efe1c8` |

* **The bastion's `openstack` CLI** gets `python-octaviaclient` 3.15.0 (group `openstack` in
  `pyproject.toml`), for `openstack loadbalancer`.
* **`deploy`** without tags: 17 minutes, `failed=0`, no `fatal`. The handlers that ran: the five
  Octavia containers, HAProxy and ProxySQL (the role `loadbalancer`'s stop and start
  sequence), `cron`, Prometheus' server and the OpenStack exporter. ProxySQL was missing from
  this ADR's list: Kolla adds the users and rules of Octavia's databases to it
  (`proxysql-config`). The other changed tasks outside the role `octavia` are those Kolla
  repeats at each `deploy` (bootstrap containers, fernet keys, OVN connection settings, the
  services' users in Keystone); none of them restarted a container.
* **Checks:**
  * compute services, the six agents and the volume services up;
  * `openstack loadbalancer provider list`: `ovn` only; the endpoints `internal`
    (`api-int.akasha.internal:9876`) and `public` (`api.akasha.internal:9876`);
  * 36 Prometheus targets up, Octavia's endpoints among the blackbox exporter's;
  * the five containers up, none restarted; the four with a health check healthy.
* **The load balancer** (`o7c-`), between two CirrOS instances, one on each compute:
  * `provider ovn`, `ACTIVE`, `ONLINE`; a TCP listener on 22, a pool with `SOURCE_IP_PORT`, two
    members `ONLINE`, a TCP health monitor (5 s, 2 retries), a floating IP on the VIP;
  * each instance's host key was recorded through its own floating IP, then both keys were
    copied under the load balancer's address, so every connection through it was checked;
  * 12 connections through it: 8 reached `o7c-os-cmp01` and 4 `o7c-os-cmp02`;
  * with `o7c-os-cmp02` stopped, its member went to `ERROR` and 6 connections out of 6 reached
    `o7c-os-cmp01`;
  * everything deleted (`loadbalancer delete --cascade`), nothing left.
* **Memory on `os-ctl01`:** `MemAvailable` 2028 MiB before, 1268 MiB right after the test,
  1254 MiB an hour later; the lowest Prometheus recorded before the end of the test was
  1358 MiB. Octavia's containers hold about 704 MiB (`docker stats`: API 161, driver agent
  162, health manager 151, housekeeping 111, worker 120), the top of the estimate. The
  computes did not change (about 5600 MiB available each).

## Updates

* 2026-11-30, from step 7c's measurements, with the owner's choice:
  * **The floor holds, with little room:** about 230 MiB above 1 GiB on `os-ctl01`. `mariadb`
    still grows (415 MiB on the morning of 2026-11-30, 499 MiB in the evening) towards its
    ceiling, set by `innodb_buffer_pool_size = 512M` (about 600 to 700 MiB, ESTIMATED), and
    Prometheus' head compaction takes about 100 MiB every two hours (ADR-0056 Updates). The
    floor will likely be crossed within days of normal use (INFERRED).
  * **Options weighed:** the three amphora-only containers off (about 380 MiB, measured); a
    smaller InnoDB buffer pool (about 128 MiB at the ceiling, ESTIMATED); the VNC console off
    (about 118 MiB, kept in ADR-0055); more memory for `os-ctl01` (a reboot, untested cold
    boot, open question A1); Prometheus' server and Alertmanager moved to the owner's home
    laptop (open question B20, step 2: about 200 to 300 MiB, ESTIMATED from the containers'
    sizes and the compaction dips).
  * **The owner chose** to keep Kolla's five Octavia containers and to move Prometheus' server
    and Alertmanager to the home laptop next, in step 7d: the laptop's preparation (B20 step
    0), then the monitoring at home (step 2), then the external watcher (step 1), each
    validated separately. Until then `os-ctl01` runs with about 230 MiB of room and no alert
    reaches anyone; the owner accepts that risk.
* 2026-12-04, from step 7e-1: with Prometheus' server gone to the home node (ADR-0059), the
  lowest `MemAvailable` on `os-ctl01` over 17.8 hours was 1201 MiB; `mariadb` grew from 519 to
  586 MiB over that time. `os-ctl01` gets 9 GiB in step 8
  ([ADR-0061](0061-controller-memory-and-horizon.md)).

## More Information

* Kolla-Ansible's source at the pinned commit: `ansible/group_vars/all/octavia.yml`,
  `roles/octavia/{defaults/main.yml,tasks/deploy.yml,tasks/precheck.yml,tasks/bootstrap.yml,tasks/register.yml,templates/octavia.conf.j2}`,
  `roles/prometheus/defaults/main.yml`, `roles/cron/tasks/config.yml`,
  `doc/source/reference/networking/octavia.rst`.
* Octavia: `octavia/cmd/house_keeping.py`, `octavia/controller/housekeeping/house_keeping.py`.
* Research: [research/02](../research/02-topology-and-nesting.md),
  [research/03](../research/03-kolla-2026.1-findings.md).
* Related: ADR-0006, ADR-0010, ADR-0017, ADR-0052, ADR-0053, ADR-0055, ADR-0056; open
  questions B18, B20.
