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
