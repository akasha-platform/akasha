---
status: accepted
date: 2026-11-29
decision-makers: dhuy21
---

# Measured memory of the OpenStack nodes: Nova's reserved memory, the metadata agent, Horizon

## Context and Problem Statement

P2 step 6 answers open question A2 for OpenStack: how much memory the deployed cloud really
uses (ADR-0054), and so what Nova may give to instances. Three settings wait for it:
* Nova's `reserved_host_memory_mb`, which stays at Nova's default of 512 (ADR-0054);
* Horizon, off until this measurement (ADR-0054);
* the room left on `os-ctl01` for step 7 (Octavia and Kolla's Prometheus).

Nova schedules on the compute's `MemTotal` minus `reserved_host_memory_mb`, with
`ram_allocation_ratio` 1.0, and counts no overhead per instance (VERIFIED, ADR-0030). Memory
that the compute uses itself, or that QEMU uses on top of an instance's RAM, is Nova's to
keep out through the reserve. Otherwise the compute runs out of memory, and its OOM killer
stops an instance's QEMU.

**The measurement (step 6a, 2026-11-29):**
* Transient units logged every 15 seconds for 4 hours on the bastion, `os-ctl01`, both
  computes and `insa`: `MemAvailable`, swap, PSI, swap-in and swap-out, the RSS of every
  QEMU, and `docker stats` every 5 minutes. On `insa`, the lab's domains only.
* After 15 minutes, a load:
  * one 1 GiB CirrOS instance on each compute, with 743 MiB written to a tmpfs in the guest;
  * two rounds of four 256 MiB instances created at once and deleted. Each round was `ACTIVE`
    after 21 seconds.

**Results:**

| | Lowest `MemAvailable` (MiB) | Notes |
|---|---|---|
| `os-ctl01` (7947) | **2485** | 2633 → 2494 over the 4 hours (−140 MiB, slowing); 3170 at step 5e, before the smoke test; no swap, PSI 0 |
| each compute (7543) | 4484 under load; about 5800 idle | PSI below 1 % for a few seconds under load |
| the bastion (768 MiB VM) | 422 under load; 225 during `deploy` (step 5e) | 16 MiB in swap, no swap-in or swap-out during the 4 hours |
| `insa` (31 839) | 4070 under load | 10 MiB swapped out under load, PSI 0 |

* **The compute's own use** (`MemTotal − MemAvailable − the instances' RSS`) is 1710 to
  1760 MiB once the cloud has done some work. It was 1372 MiB right after the deployment.
  * `neutron_ovn_metadata_agent` takes 444 to 451 MiB (230 at step 5e);
  * `nova_compute` 271 to 311 MiB (159 at step 5e);
  * a haproxy of 26 MiB for each network with instances.
* **QEMU's overhead for an instance**, measured with `smaps_rollup`: the 1 GiB instance's QEMU
  held RSS 953–954 MiB and anonymous 925–926 MiB, with about 134 MiB still free in the guest.
  That gives 35 to 65 MiB above the guest's touched memory (INFERRED: the guest's free pages
  are taken as never touched). That matches the 25–114 MiB measured on `insa` (ADR-0030).
  Planned at 100 MiB per instance.
* **`os-ctl01`**, `docker stats`, about 3.9 GiB in all:
  * Neutron about 1.5 GiB: `neutron_rpc_server` 384, `neutron_ovn_metadata_agent` 334,
    `neutron_ovn_maintenance_worker` 289, `neutron_server` 253, `neutron_periodic_worker` 246;
  * `mariadb` 349, `nova_scheduler` 236;
  * the largest growth over the 4 hours: `nova_scheduler` +58, `neutron_rpc_server` +29,
    `mariadb` +17.
* **The metadata agent's workers.** Kolla's template sets `metadata_workers = 2` for the OVN
  metadata agent, whatever `openstack_service_workers` is (VERIFIED:
  `roles/neutron/templates/neutron_ovn_metadata_agent.ini.j2`). It can be overridden in
  `config/neutron/neutron_ovn_metadata_agent.ini` (`roles/neutron/tasks/config.yml`). The
  agent runs on the three nodes. Instances only call it while they boot.
* **`insa`'s 3 GiB gate** (ADR-0030), with this measurement:
  * MemTotal 31 839 MiB;
  * minus the host's own share, 1 639 MiB at its highest (MemTotal − MemAvailable − all QEMU
    RSS);
  * minus the allocations, 25 650 MiB;
  * minus the measured QEMU overhead at its highest, 581 MiB in all (`os-ctl01` +144,
    `os-cmp01` +136, `os-cmp02` +119, core +90, router +69, bastion +23);

  gives **3 969 MiB**, above the 3 072 MiB minimum.
* **Memory given back.** When the instances were deleted, each compute's QEMU on `insa` shrank
  by up to 0.9 GiB (INFERRED: free page reporting). ADR-0030 counts every allocation in full,
  so this changes no figure.

## Decision Drivers

* No OOM on a compute when its instances use all their memory: Nova must not promise memory
  the compute needs for itself.
* `os-ctl01` keeps at least 1 GiB of `MemAvailable` at its lowest once the services of
  step 7 run (the owner's criterion, 2026-11-29). It has no swap.
* Octavia (the K3s load balancers of P4) and monitoring come before a web UI.
* `insa` keeps 3 GiB free (ADR-0030).

## Considered Options

* **`reserved_host_memory_mb` per compute:**
  * **2304 MiB**: 1760 of the compute's own use, plus 100 for each of the two instances P4
    puts on a compute, plus about 350 for the drift;
  * 2560 MiB, a wider margin;
  * 2048 MiB, a margin of about 100 MiB.
* **Savings:**
  * **`metadata_workers = 1`** on the three nodes;
  * the VNC console off (`nova_console: "none"`, VERIFIED in `group_vars/all/nova.yml`): about
    118 MiB of `nova_novncproxy` on `os-ctl01`, and no unauthenticated VNC port for each
    instance on the computes. Instances then have their console log and rescue mode only.
* **Horizon:**
  * **off, decided again after step 7 is measured**;
  * on now;
  * off for good.
* **The K3s layout of P4** (5.5–6 GiB of instances on each compute, overview), which no longer
  fits:
  * **open question B1, decided at P4**;
  * change the VMs' sizes now (ADR-0030).

## Decision Outcome

Chosen by the owner on 2026-11-29 (the options in bold). It answers the OpenStack part of open
question A2.

* **`reserved_host_memory_mb = 2304`** on both computes, in
  `infra/kolla/config/nova/nova-compute.conf` (`[DEFAULT]`). Kolla merges that file into
  `nova.conf` of the service `nova-compute` (VERIFIED: `roles/nova-cell/tasks/config.yml`).
  `ram_allocation_ratio` keeps Nova's 1.0. Nova may then place **5 239 MiB** of instances on
  each compute.
* **`metadata_workers = 1`**, in `infra/kolla/config/neutron/neutron_ovn_metadata_agent.ini`
  (`[DEFAULT]`), on the three nodes.
* **The VNC console stays** (`nova_console` keeps `novnc`): the owner keeps the instances'
  screen for debugging. B18 (the nodes' firewall) covers the VNC ports.
* **Horizon stays off.** It is decided again once step 7 is deployed and measured.
* **Room on `os-ctl01` for step 7:** 2485 − 1024 ≈ **1.4 GiB**, less the drift and whatever
  `metadata_workers` saves. Octavia and Prometheus are estimated at 0.6 to 1.0 GiB
  (ESTIMATED, research/03). Step 7 measures them against the 1 GiB floor.
* **The bastion keeps 768 MiB** (ADR-0030): 225 MiB at its lowest during `deploy`, and a little
  swap, never during normal work. Its memory during a sandboxed `tofu` run with the OpenStack
  provider (ADR-0032) is measured at P3 (open question A25).
* **P4:** 5 239 MiB per compute is below the 5.5–6 GiB of the planned K3s layout. Open question
  B1 records it, and P4 chooses the cuts.

### Consequences

* Good, because a compute cannot be promised the memory it uses itself: with both P4
  instances full, about 350 MiB stays free.
* Good, because the reserve comes from a measurement under load, not from an estimate.
* Good, because one metadata worker per node saves memory on the controller and on both
  computes, for a service used only at boot.
* Bad, because each compute gives instances 5.1 GiB instead of the 7 GiB Nova saw before, and
  the K3s layout of P4 has to shrink.
* Bad, because the drift on `os-ctl01` is measured over 4 hours only: step 6d measures it
  again, and step 7 starts Prometheus, which then watches it continuously.
* Bad, because one metadata worker serves the instances' boots one at a time. INFERRED: that
  is enough for a few instances at once.
* Neutral: the reserve is the same on both computes. A compute that carries more instances
  than P4 plans needs more.

### Confirmation

Step 6d, after `kolla-ansible reconfigure` of Nova and Neutron:
* each compute's Placement inventory shows `MEMORY_MB` with `reserved` 2304;
* `metadata_workers = 1` in the agent's configuration on the three nodes, and the agent's
  memory measured again, with what it saved;
* `MemAvailable` on the four VMs measured again, to compare with this measurement (the drift);
* an instance still boots and gets its key from the metadata service.

### Implementation (2026-11-29): step 6d

**The change** (PR #104). The bastion's clone was updated first (runbook `bastion.md`, "Update
the code"), then, in a Kolla session, `kolla-ansible reconfigure -t nova-cell,neutron`:
* `exit=0` after 5 minutes, `failed=0` on every host;
* the handlers that ran: restart `nova-compute` (both computes), wait for the compute services'
  versions, restart `neutron-ovn-metadata-agent` (three nodes). The start times of every
  container on the three nodes, before and after, show that nothing else restarted;
* the rendered files: `reserved_host_memory_mb = 2304` in `/etc/kolla/nova-compute/nova.conf`
  on both computes, `metadata_workers = 1` in the agent's file on the three nodes;
* Placement, one minute later (openstacksdk): `MEMORY_MB` total 7543, reserved 2304, allocation
  ratio 1.0, on `os-cmp01` and `os-cmp02`;
* one CirrOS instance on each compute booted and got its SSH key from the metadata service.
  Then everything named `d6-` was deleted (none left).

**The revert** (PR #105, Updates): `reconfigure -t neutron`, `exit=0` after 2 minutes. Only the
handler that restarts `neutron-ovn-metadata-agent` ran, and the three nodes have
`metadata_workers = 2` again.

**The second measurement,** at 16:58 UTC, 10.6 hours after the end of step 6a, without load
(`MemAvailable`, MiB, one reading on each host):

| | Step 6a | Step 6d | Notes |
|---|---|---|---|
| `os-ctl01` | hourly means 2663 → 2579; lowest 2485 | 2521 | the metadata agent restarted at 11:25 UTC: 231 MiB instead of 334 |
| each compute | about 5810 to 5850 idle | 6067 and 6071 | the agent (444 → 230) and `nova_compute` (302 → 258) restarted |
| the bastion | 492 at the start, 528 at the end | 510 | 16 MiB in swap, unchanged |
| `insa` | 5771 at the end | 5883 | each lab QEMU's RSS at or below its value at the end of step 6a |

* **`os-ctl01`.** The containers that have run since the deployment grew by about 140 MiB in
  the 10.6 hours: `neutron_periodic_worker` 246 → 340, `mariadb` 349 → 380, each of the
  others by 4 MiB or less. In step 6a the growth was elsewhere: `nova_scheduler` grew by 58 MiB
  under load and by 3 MiB in these 10.6 hours, while `neutron_periodic_worker` stayed flat.
  Memory grows in steps with activity, not steadily with time (INFERRED from two
  measurements; the cause of the periodic worker's step is not known).
* **The room for step 7.** `MemAvailable` on `os-ctl01` dips by about 100 MiB for one reading
  every few minutes (step 6a's log). With the metadata agent grown back (its `privsep-helper`
  daemons, Updates), it is about 2420 now, and its lowest about 2320 to 2360: 2356 was read
  after an instance booted. The room for step 7 is therefore about **1.3 GiB** (2356 − 1024),
  not 1.4. Step 7 measures Octavia and Prometheus against it.
* **The computes.** With the agent and `nova_compute` grown back, each is about 5810, as in
  step 6a: no drift, and the reserve of 2304 holds.
* **`insa`.** Its gate of 3969 MiB uses the highest values of step 6a and does not change.

**Confirmation:** the four items pass. The second one ended with Kolla's value again
(Updates).

## More Information

* The logs of step 6a stayed on the owner's laptop. They are not in the repository.
* **The transient units on `insa`.** `RuntimeMaxSec` ends a unit with a timeout, which systemd
  counts as failed. On `insa` the unit stayed `failed` until `systemctl reset-failed`, and so
  would have been listed by `systemctl --failed` on the school's machine. A sampler should
  end its own loop with exit code 0 instead.
* Kolla-Ansible's source at the pinned commit:
  * `roles/neutron/templates/neutron_ovn_metadata_agent.ini.j2`, `roles/neutron/tasks/config.yml`;
  * `roles/nova-cell/templates/nova.conf.j2` (`reserved_host_memory_mb = 0` for Ironic
    only), `roles/nova-cell/tasks/config.yml`;
  * `group_vars/all/nova.yml` (`nova_console`).
* Research: [research/02](../research/02-topology-and-nesting.md),
  [research/03](../research/03-kolla-2026.1-findings.md).
* Related: ADR-0016, ADR-0030, ADR-0041, ADR-0054.

## Updates

* 2026-11-29, from step 6d, with the owner's choice:
  * **`metadata_workers` saves no memory.** In Neutron `stable/2026.1`, the OVN metadata
    agent's `metadata_workers` is a number of worker *threads*, 0 by default with ML2/OVN
    (VERIFIED: `neutron/conf/agent/metadata/config.py`,
    `neutron/agent/ovn/metadata/server_socket.py`). Threads share the process's memory. The
    saving of about 100–150 MiB per node assumed above was an estimate, never checked in
    Neutron's source.
  * **What the agent's memory is.** `docker top` after instances had booted, with one worker:
    * one agent process of about 150 MiB;
    * `privsep-helper` daemons of about 117 MiB each, which run the agent's privileged
      operations (namespaces, interfaces): two on `os-ctl01` and three on each compute. They
      start as networks and instances appear, which explains the growth from about 230 to
      440 MiB.

    The container was back to about 440 MiB on the computes and 332 MiB on `os-ctl01`, as
    before the change.
  * **The owner chose to go back to Kolla's value** (2): the override
    `config/neutron/neutron_ovn_metadata_agent.ini` is removed, and step 6d runs
    `reconfigure -t neutron` again. A deviation from Kolla without a benefit is not kept.
  * The room on `os-ctl01` for step 7 (about 1.4 GiB) is unchanged: it comes from the lowest
    `MemAvailable` measured, which this saving was never part of.
* 2026-12-04, after step 7 was measured (step 7e-1): **Horizon is decided by
  [ADR-0061](0061-controller-memory-and-horizon.md):** on, once `os-ctl01` has 9 GiB in step 8.
  The 1 GiB floor stays.
