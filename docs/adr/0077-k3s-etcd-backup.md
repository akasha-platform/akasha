---
status: accepted
date: 2026-12-20
decision-makers: dhuy21
---

# The K3s cluster's etcd goes off-site with restic

## Context and Problem Statement

The cluster has one server ([ADR-0010](0010-kubernetes-on-openstack.md)): etcd, with every object and
Secret of the cluster, is on the root disk of `k3s-server-1` alone. K3s already takes a snapshot every
day at 00:00 and 12:00 and keeps five, by default, but on that same disk
(VERIFIED: https://docs.k3s.io/cli/etcd-snapshot). Losing the VM loses both.

[ADR-0012](0012-object-storage-and-backups.md) planned to send them to an in-lab S3, `versitygw` on
`core`, never installed for lack of a user. Since then `core` and `os-ctl01` back up to AWS with restic
([ADR-0049](0049-openbao-daily-backup.md), [ADR-0062](0062-daily-mariadb-backup-off-site.md)), with a
tested restore each. Where do etcd's snapshots go?

Goal served (architecture overview §6): data and backups outlive the host.

## Considered Options

* **restic to the backup bucket on AWS**, as for OpenBao and MariaDB.
* K3s' own upload (`etcd-s3`) to AWS.
* K3s' own upload to `versitygw` on `core`, as ADR-0012 planned.

## Decision Outcome

Chosen by the owner on 2026-12-20: **restic to the backup bucket**. It departs from ADR-0012 for etcd.

* **K3s** keeps taking its snapshots with its defaults; nothing changes in its configuration.
* **The job**, `akasha-k3s-backup.timer` on the server, at 00:30 and 12:30 UTC: the newest snapshot must
  be less than 13 hours old, then restic sends the directory to the repository `k3s`, then
  healthchecks.io gets a ping, or `/fail`. At most about 12 hours of changes are lost.
* **AWS:** the user `akasha-backup-k3s`, append-only within `k3s/`, like the two others. The key, the
  repository's password and the ping URL are in `~/akasha-private/backup_k3s.yml`, and on the server for
  root only.
* **Ansible:** role `k3s_backup`, in `k3s.yml` with `--tags backup` only: an ordinary run does not need
  the private file.
* **The server's token**, without which a snapshot cannot be restored, stays in OpenBao
  (`kv/k3s/server-token`, ADR-0075), itself backed up off-site. Snapshot and token are never together.

### Consequences

* Good, because the cluster's state survives the loss of `insa`, encrypted before it leaves the lab.
* Good, because a stolen key of the server can add to the repository, not destroy it: Object Lock keeps
  every version for 90 days (ADR-0048).
* Good, because there is no new service, certificate or firewall rule, and a third use of a known way.
* Bad, because a restore has one more step: take the snapshot out of restic first.
* Bad, because the access key is long-lived and rotated by hand, as for the two others. IAM Roles
  Anywhere (ADR-0070) would need a way from the cluster to OpenBao, which does not exist.
* Bad, because volumes are not in etcd: PostgreSQL's data has its own backup, in P5. `versitygw` is
  weighed again there.
* Compared with the industry: K3s' and RKE2's own upload to S3 is the usual way. It wants a key that may
  delete, kept in the cluster or in K3s' configuration, and a snapshot's objects other than Secrets are
  readable by whoever reads the bucket. restic is stricter, at the cost of one script.

### Confirmation

Before the lab, on two throwaway VMs with a stand-in for S3: a first run stops until the repository
exists; a snapshot of 7.2 MiB takes 2.2 MiB in the repository and the same snapshot sent again takes
nothing; restored, it has the same SHA-256; restic peaks at 69 MiB; no secret in the journal; a second
run of the role changes nothing. No snapshot, an empty or a 14-hour-old one: the job fails and says so.

On the lab: step 4f-1, runbook [backups.md](../runbooks/backups.md), "k3s". A cluster rebuilt from a
snapshot, on a new server: step 4f-2.

## More Information

* Restoring to a new host needs the server's token: https://docs.k3s.io/cli/etcd-snapshot#restoring-to-new-hosts
* Related: ADR-0010, ADR-0012, ADR-0048, ADR-0049, ADR-0060, ADR-0062, ADR-0075.

## Updates

* 2026-12-22 (P4 step 4f-1 done on the lab):
  * K3s' own schedule seen on the server: 5 snapshots of 9.8 MB, at 00:00 and 12:00 UTC.
  * The role stopped at its last check until the repository existed, as planned. restic's error, "the
    specified key does not exist", already showed that the key was valid and could list the bucket.
  * First run: the 5 snapshots, 46.7 MiB, take 7.2 MiB in the repository; 1.6 s of CPU, a memory peak
    of 136 MiB, twice the throwaway VM's because it read five snapshots (the next runs read one more).
    The ping reached healthchecks.io.
  * The role run again: no change, its checks pass. The newest snapshot taken out of the repository has
    the same SHA-256 as on the server's disk.
  * The first run by the timer is due at 00:30 UTC the next night; it is looked at before step 4f-2.
* 2026-12-23: the timer's first runs, at 00:31 and 12:35 UTC: 4.4 then 1.9 MiB stored, 91 to
  116 MiB of memory, the healthchecks.io check green. About 2 MiB a run, so the 400 MB in 90 days
  estimated above holds (ESTIMATED).
* 2026-12-23 (step 4f-2, rehearsed on throwaway VMs, runbook [k3s.md](../runbooks/k3s.md), "Restore
  the cluster on a new server"): a server replaced and its etcd restored from a snapshot with the old
  tokens; a mark written before the snapshot is back, one written after it is gone; the workers join
  without a change. Four traps met, none in K3s' documentation for a new host: `--token-file` is
  ignored by a restore (`K3S_TOKEN` works); a K3s started after a failed restore makes a new, empty
  cluster; the agents' token must be the old one (ADR-0075 Updates); the restored node keeps the old
  VM's OpenStack ID, and deleting it the usual way hangs, since K3s then tries to remove the only
  member of etcd. Not rehearsed: restic's download from S3 on the new server, checked on the lab in
  step 4f-1.
* 2026-12-26 (step 4f-2 done on the lab, runbook [k3s.md](../runbooks/k3s.md), "Restore the cluster on
  a new server"): a fresh snapshot sent off-site, the same SHA-256 on the server and in the
  repository; `tofu apply` replaced the server in 29 s (destroyed in 7 s, created in 22 s), with the
  same addresses and a new OpenStack ID. On the new VM, restic took the snapshot back from AWS with the
  same SHA-256; the reset said "membership has been reset"; two starts without "newer than datastore";
  a Secret decrypted; the mark written before the snapshot is back, the one written after it is gone;
  the node registered again with the new ID, no node password refused; the workers joined with their
  old token and name; the whole playbook passed, and a second run kept K3s' start times; the backup
  runs again (first copy 1.4 s of CPU, 77.5 MiB). What the rehearsal did not show:
  * `os-cmp01` panicked during step 8 and stopped the new server and a worker: `insa` swaps the lab's
    memory and the computes run VMs themselves (ADR-0078). The restored etcd came back intact when
    the VMs were started again.
  * Step 9 needs a snapshot younger than 13 hours on the new server, or the job fails and sends
    `/fail`: K3s takes its first one at the next 00:00 or 12:00 UTC, so step 9 takes one first.
  * The admin token of OpenBao lives 1 hour and `renew` cannot bring back an expired one: after a
    break, log in again. A command block whose lines do not depend on each other ran on after a
    failure; the blocks now stop at the first one (`&&`, guards on the workers' and the server's
    state before the reset).
  * The VMs' security groups drop ICMP: the link is measured on the router, `ping 10.10.0.1`.
  * The new server runs the image's kernel, 6.12.116, until its next reboot (the others 6.12.122).
