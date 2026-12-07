---
status: accepted
date: 2026-11-08
decision-makers: dhuy21
---

# Replace DevStack with Kolla-Ansible 2026.1 on Debian 13

## Context and Problem Statement

The TD2 lab used DevStack, which broke after almost every reboot. DevStack's own FAQ states
it is for development and CI, not for persistent use, and it has no upgrade path.

## Considered Options

* Keep DevStack
* Kolla-Ansible
* OpenStack-Ansible (LXC containers)
* Canonical Sunbeam

## Decision Outcome

Chosen option: "Kolla-Ansible", release **2026.1 Gazpacho** (SLURP, direct upgrade path to
2027.1), on **Debian 13** hosts. Kolla is Ansible-driven like the rest of the repo, restarts
containers after reboots, supports `upgrade`, `mariadb-recovery` and `mariadb-backup`, and is
the most used self-deployed tool alongside OpenStack-Ansible (2023 survey: 59 vs 58
production users). Sunbeam was rejected (Ubuntu only, 16 GiB single-node / 32 GiB per HA node).

Verified 2026.1 specifics to handle: Swift is removed; Heat and fluentd are enabled by
default; `cinder_backup` defaults to a Ceph driver; Galera buffer pool defaults to 40% of
RAM; chrony is no longer deployed (host NTP required); Secure RBAC defaults are enforced.

### Consequences

* Good, because the cloud survives reboots and can be upgraded.
* Bad, because single-controller Galera recovery after power loss is unclear and must be tested.

### Confirmation

Cold-boot test (`virsh destroy` of all VMs) and documented recovery runbook in phase P2.

## Updates

* 2026-12-06 (P2 step 8c-2, open question A1): **single-node Galera comes back alone after a
  power loss.** All six VMs were killed with `virsh destroy`, then started by the runbook,
  router first. MariaDB recovered its position (`mysqld_safe WSREP: Recovered position …:477900`),
  found `safe_to_bootstrap: 1` (Galera sets it when the node is the only member of its primary
  component), and was `Synchronized with group` 14 s after its start. No
  `kolla-ansible mariadb-recovery` was needed; no Kolla unit restarted (`NRestarts=0`); the
  29 containers with a health check were healthy and the smoke test passed (instances on both
  computes, SSH and ping from the bastion, metadata). Limits of the test:
  * `virsh destroy` kills QEMU while `insa` runs on: writes handed to QEMU still reach the qcow2
    disks through the host's page cache (libvirt's default `cache=writeback`). A power cut of
    `insa` would also lose that cache (INFERRED). Cinder's raw LV uses `cache=none`.
  * MariaDB runs with `innodb_flush_log_at_trx_commit=0`: up to about one second of commits can
    be lost on a real power cut.
  * Cinder held no volume during the crash.
  * After the test the VMs had to be started again by hand: a stale systemd scope refused the
    router's first start (`UnitExists`, ADR-0033 Updates; step 8e scripts the start).

## More Information

[research/03-kolla-2026.1-findings.md](../research/03-kolla-2026.1-findings.md)
