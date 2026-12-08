---
status: accepted
date: 2026-12-04
decision-makers: dhuy21
---

# More memory for the controller: `insa` keeps 2 GiB free, `os-ctl01` gets 9 GiB, Horizon on

## Context and Problem Statement

Horizon, OpenStack's web dashboard, has been off since the first deployment (ADR-0054). ADR-0055
deferred it until step 7 was deployed and measured. Step 7e-1 measured the OpenStack nodes for
17.8 hours after Kolla's Prometheus server left `os-ctl01` (2026-12-04, 03:00 to 20:48 UTC, from
the home node's Prometheus, 97.6 % of the samples present):

| Node | MemTotal | Lowest `MemAvailable` | Own use, highest |
|---|---|---|---|
| `os-ctl01` | 7948 MiB | 1201 MiB | 6747 MiB |
| `os-cmp01` | 7543 MiB | 5578 MiB | 1965 MiB |
| `os-cmp02` | 7543 MiB | 5576 MiB | 1967 MiB |

* `os-ctl01` keeps about 177 MiB above its 1 GiB floor (ADR-0055).
* `mariadb` still grows: 519 to 586 MiB over the window. Its ceiling, set by
  `innodb_buffer_pool_size = 512M`, is about 600 to 700 MiB (ADR-0057 Updates, ESTIMATED), so the
  lowest `MemAvailable` may reach about 1090 to 1190 MiB (INFERRED).
* Horizon in Kolla 2026.1 is one uWSGI process with one thread here: `horizon_wsgi_processes`
  follows `openstack_service_workers`, which is 1 (VERIFIED, `roles/horizon/defaults/main.yml`
  and `roles/service-uwsgi-config` at the pinned commit). Comparable single-process containers
  on `os-ctl01` hold 196 MiB (`nova_api`) and 259 MiB (`neutron_server`), so Horizon would take
  about 150 to 250 MiB (ESTIMATED).

Horizon on the current controller would take it below its floor. ADR-0030 keeps at least 3 GiB
of `insa`'s memory free by plan, and says that more memory for the controller comes from the
K3s guests, not from that margin.

## Decision Drivers

* The 1 GiB floor on `os-ctl01` protects Galera and RabbitMQ from the OOM killer (ADR-0055).
* `insa` is lent by the school (ADR-0027): its desktop, and `linux2024` when the owner starts
  it, must keep enough memory.
* A dashboard helps to look around the cloud and to show it; every action is also possible with
  the `openstack` CLI and, from P3, with OpenTofu.

## Considered Options

* Horizon off until the controller has more memory.
* Horizon on; the three amphora-only containers of Octavia off (about 380 MiB, measured,
  ADR-0057 Updates).
* Horizon on; a smaller InnoDB buffer pool (512M to 256M, about 128 MiB at the ceiling,
  ESTIMATED): not enough on its own.
* Horizon on only for demonstrations, then off and its container removed by hand.
* `insa` keeps 2 GiB free instead of 3, `os-ctl01` gets the difference, Horizon on.

## Decision Outcome

Chosen by the owner on 2026-12-04: **`insa` keeps 2 GiB free, `os-ctl01` gets 9 GiB, Horizon
on.**

* **ADR-0030's minimum becomes 2 GiB**, still counted by plan: VM allocations plus the host's own
  use ≤ MemTotal − 2 GiB. ADR-0030's rule that the controller's extra memory comes from the K3s
  guests no longer holds for this 1 GiB.
* **`os-ctl01`: `memory_mib` 8192 to 9216** in OpenTofu (`live/l0-host/openstack.tf`).
* **Horizon on** (`enable_horizon`) once `os-ctl01` has its 9 GiB. The 1 GiB floor stays.
* **Done in step 8.** A new memory size takes effect only when the guest is shut down and
  started again (INFERRED), which is a cold start of the controller and of its single-node
  Galera: step 8 tests exactly that (open question A1, `mariadb-recovery`). Until then Horizon
  stays off and step 7 closes without it.

The budget with the new size:

| | MiB |
|---|---|
| MemTotal of `insa` | 31 839 |
| VM allocations (25 650 + 1024) | 26 674 |
| Host's own use, planned (ADR-0030) | 3 072 |
| **Free by plan** | **2 093** (minimum 2 048) |
| Free with the step-6 gate's measured host share (2158) and QEMU overhead (410) | about 2 597 |

On `os-ctl01`: about 2225 MiB at its lowest, about 1860 to 2060 MiB once `mariadb` reaches its
ceiling and Horizon runs, so about 0.8 to 1 GiB above the floor (ESTIMATED). `mariadb`'s buffer
pool is fixed (`config/galera.cnf`) and does not grow with the guest's memory.

### Consequences

* Good, because Horizon runs and the controller's margin above its floor grows from about 0.2 to
  about 0.8–1 GiB.
* Good, because the OOM order of ADR-0043 still holds: at 9 GiB the controller weighs about 164
  thousandths, below the 200 between `os-cmp01` (800) and `os-ctl01` (600).
* Bad, because the school's host keeps less memory for its desktop and for whatever the school
  runs on it: 2 GiB by plan, about 45 MiB above the new minimum. The step-6 gate measured the
  host with nobody on the desktop (ADR-0030 Updates).
* Bad, because the change needs a cold start of the controller, still untested (A1).
* Bad, because the K3s guests of P4 cannot take this 1 GiB any more (open question B1).

### Confirmation

In step 8:
* `tofu plan` changes the memory of `os-ctl01` in place, and replaces no domain and no disk.
* The RAM gate of ADR-0030 (step 6d-2's method) is repeated with all six VMs: at least 2 GiB of
  `insa`'s memory stays available.
* With Horizon running, the lowest `MemAvailable` on `os-ctl01` stays at least 1 GiB.
* Horizon answers over TLS on the VIPs and a login with Keystone works.

## Updates

* 2026-12-06 (P2 step 8c-1): `os-ctl01` has 9 GiB (`MemTotal` 8944 MiB, was 7948).
  * Provider `dmacvicar/libvirt` 0.9.9 updates the domain in place: it shuts the guest down
    (ACPI, 60 s), undefines and defines it, then starts it if the plan says `running`; past
    60 s it destroys the guest. A clean shutdown of `os-ctl01` took 67 s, so the guest was shut
    down by hand first; the apply then only redefined it (`1 changed`, a second plan empty).
* 2026-12-06 (P2 step 8c-3): **the RAM gate passed with all six VMs**, by a changed method
  (owner's choice): each OpenStack node read a sparse file in 1 GiB chunks until its QEMU RSS
  reached its allocation, instead of holding anonymous memory, which would have pushed
  `os-ctl01` below its 1 GiB floor with Kolla running. Stop rules: `MemAvailable` below 2 GiB,
  swap-out above 1 MiB between two checks, swap use up by 64 MiB, or memory pressure (PSI
  `some avg10`) at 10 %; swap-in and lower pressure only recorded.
  * Lowest `MemAvailable` on `insa` 3 616 MiB, `MemFree` 289 MiB; no swap-in or swap-out;
    PSI at most 1.23 %, while `insa` reclaimed about 3.9 GiB of its own page cache.
  * QEMU RSS: `os-cmp02` 7 605, `os-cmp01` 7 629, `os-ctl01` 9 281 MiB; the host's share
    (MemTotal − MemAvailable − ΣRSS) 2 069 MiB.
  * With the small VMs at their allocations and the step-6 overhead, about 2 690 MiB would stay
    available (ESTIMATED).
* 2026-12-06 (P2 step 8d): Horizon on (`enable_horizon: true`), deployed with
  `kolla-ansible deploy -t horizon,loadbalancer`: `-t horizon` alone writes HAProxy's files
  but restarts nothing. HAProxy and ProxySQL restart once (ProxySQL gets a `horizon` user file,
  although Horizon uses no database). The laptop's browser trusts the lab's root
  ([ADR-0047](0047-openbao-tls-and-network-access.md) Updates).
* 2026-12-07 (P2 step 8d): **Horizon passed its Confirmation.** Deployed at 08:13 UTC
  (`failed=0`; keepalived did not restart, so the VIPs stayed); 30 containers healthy; 80 and
  443 on both VIPs, 3306 on the internal one only; the login page over TLS from the bastion and
  a login as `admin` from the laptop (Overview, Hypervisors, Network Agents, Load Balancers).
  * Memory of `os-ctl01` from the home node's Prometheus, 08:15 to 19:42 UTC (664 samples):
    `MemAvailable` 2 105 MiB at the start, **lowest 1 497 MiB** (17:06), flat between about
    1 500 and 1 520 MiB from 12:30 on. `AnonPages` grew by 546 MiB, most of it in the first
    hours: the `horizon` container went from 184 to about 383 MiB and stayed there.
  * The nightly backup was not inside that window: the backup the night before, without
    Horizon, took `MemAvailable` down by 157 MiB, so about 1 340 MiB would remain (ESTIMATED).
    The owner closed the gate after 11.5 hours instead of 24 (2026-12-07); the alert at
    1 GiB keeps watching.

## More Information

* Not checked yet: how the OpenTofu provider `dmacvicar/libvirt` applies a new `memory`: an update
  of the domain's definition, or a replacement. The plan of step 8 checks it in the provider's
  source before any `apply`.
* Kolla-Ansible at the pinned commit: `ansible/roles/horizon/defaults/main.yml`
  (`horizon_wsgi_processes`, `horizon_wsgi_threads`), `ansible/roles/service-uwsgi-config`,
  `ansible/group_vars/all/horizon.yml`.
* Related: ADR-0027, ADR-0030, ADR-0043, ADR-0054, ADR-0055, ADR-0057; open questions A1, B1.
* 2026-12-08 ([ADR-0066](0066-l2-openstack-resources.md) Updates): Horizon's login gets a
  domain drop-down (`horizon_keystone_multidomain: true`, choices `Default` and `akasha`), so
  that the owner's daily user of the domain `akasha` can log in; the admin chooses `Default`,
  the first choice.
