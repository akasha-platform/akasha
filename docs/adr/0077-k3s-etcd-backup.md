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
