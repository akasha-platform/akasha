---
status: accepted
date: 2026-12-05
decision-makers: dhuy21
---

# Daily MariaDB backup on the controller, copied off-site with restic

## Context and Problem Statement

P2 step 8 tests a cold boot of the whole lab (open question A1). The OpenStack database (single-node
Galera on `os-ctl01`, ADR-0054) has no backup yet: a failed recovery, a broken disk or the loss of
`insa` would lose every project, image record, network and instance of the cloud. Step 8b adds a
backup before step 8c stops anything.

What Kolla-Ansible does (VERIFIED at the pinned commit, and in Kolla's `stable/2026.1` image
sources):
* **Enabling.** `enable_mariabackup: true`, then `kolla-ansible reconfigure -t mariadb`:
  * the database user `backup_shard_<shard id>` with `RELOAD, PROCESS, LOCK TABLES, BINLOG
    MONITOR`, and the right to create and fill `mysql.mariadb_backup_history`, which `mariabackup
    --history` writes;
  * `/etc/kolla/mariabackup/` on the first MariaDB host, whose `my.cnf` holds that user's password
    (`mariadb_backup_database_password`, already in Kolla's passwords) and the lab's CA when the
    database uses TLS (`roles/mariadb/tasks/{config,register}.yml`, `templates/backup.my.cnf.j2`).
* **A backup.** `kolla-ansible mariadb-backup` starts a one-shot container `mariabackup` from the
  running MariaDB container's image, with the volumes `mariadb` (read), `mariadb_backup` (written)
  and `kolla_logs`, and runs `kolla_set_configs && kolla_mariadb_backup.sh` with
  `BACKUP_TYPE=full` (`roles/mariadb/tasks/backup.yml`).
* **The script** (`docker/mariadb-server/backup.sh` in Kolla) runs `mariabackup --backup
  --stream=xbstream | gzip` into `/backup/full-<date>/mysqlbackup-<date>.qp.xbc.xbs.gz`. It is a hot
  backup: the cloud keeps running. Nothing removes older backups. (`mariadb_backup_target: replica`
  in `group_vars` is used nowhere.)
* **Kolla schedules nothing.** Its documentation suggests a daily full backup kept two weeks and
  an hourly incremental kept one day. The restore is manual: `mbstream -x`, `mariabackup
  --prepare`, stop MariaDB, `--copy-back`, start (`doc/source/admin/mariadb-backup-and-restore.rst`).

The pattern to follow exists: `core` backs OpenBao up every day with restic to the bucket of
ADR-0048, with its own append-only IAM user, and a tested restore (ADR-0049).

## Decision Drivers

* Nothing runs on the bastion unattended: its SSH access to the nodes needs the operator's 8-hour
  certificate (ADR-0050).
* `os-ctl01` is short of memory until step 8c gives it 9 GiB (ADR-0061).
* The same narrow credentials and the same failure visibility as `core`'s backup (ADR-0049).
* Restore must be tested, not assumed.

## Considered Options

* **Who runs it:** **a timer on `os-ctl01`**; the operator by hand from the bastion; a timer on
  the bastion.
* **Schedule:** **a full backup every day, 7 kept on `os-ctl01`**; daily full plus hourly
  incremental; weekly full.
* **Off-site:** **restic to the existing bucket**; none.
* **Watching it:** **a second healthchecks.io check**; a metric for the home node's Prometheus;
  none.

## Decision Outcome

Chosen by the owner on 2026-12-05 (the options in bold).

* **Kolla.** `enable_mariabackup: true` in `globals.d`, then `reconfigure -t mariadb` once.
* **The job,** `akasha-mariadb-backup.timer` on `os-ctl01`, daily at night, `Persistent`:
  1. it runs the container exactly as Kolla's `mariadb-backup` does: the running MariaDB
     container's image, the same volumes, the same command and `BACKUP_TYPE=full`. No Kolla, no
     SSH, no new database credential: the backup user's password stays in Kolla's `my.cnf`;
  2. `restic backup --host os-ctl01 --tag mariadb` of every `full-*` directory of the volume, to
     the repository `mariadb` of the backup bucket (ADR-0048): restic deduplicates what it already
     sent, so a day whose upload failed goes with the next run. restic encrypts it before it
     leaves the lab;
  3. it keeps the 7 newest `full-*` directories in the volume `mariadb_backup` and removes the
     older ones;
  4. on success it pings a healthchecks.io check; on failure it pings the check's `/fail`.
* **AWS.** The IAM user `akasha-backup-mariadb`, an access key and no console. Its policy is
  append-only within `mariadb/` (delete under `mariadb/locks/` only), with the same explicit deny
  as `core`'s; the lifecycle gains `locks-mariadb`. The key and a new restic password go straight
  into `~/akasha-private/backup_mariadb.yml`, never on a screen; the `laptop` repository backs
  that file up.
* **restic 0.20.0**, the pinned binary of ADR-0049, with its SHA-256, cooldown and Renovate.
* **The dead man's switch.** A healthchecks.io check `akasha-mariadb-backup`, period 1 day, grace
  a few hours, notifying the Discord channel of ADR-0060. Its ping URL is a secret of the same
  private file.
* **Ansible.** A role applied by `openstack-nodes.yml` to the first controller, from the laptop
  with `-e "@$HOME/akasha-private/backup_mariadb.yml"`, like `core`'s. It checks the timer, the last
  result and the age of the newest snapshot, like `openbao_backup`.
* **Recovery chain:** the paper restores `laptop`; `laptop` holds `backup_mariadb.yml`, which opens
  `mariadb`; the backup is prepared and copied back by the runbook.

### Consequences

* Good, because the cloud's database survives a failed cold boot, a lost disk and the loss of
  `insa`, at most a day old.
* Good, because the job needs no Kolla run and no access from the bastion, and adds no database
  credential.
* Good, because a missing or failed backup reaches the owner on Discord within a day.
* Bad, because the access key and the healthchecks.io URL are long-lived secrets on `os-ctl01`,
  rotated by hand.
* Bad, because the backup and restic take memory on `os-ctl01` at night, while it has about
  177 MiB above its floor (ESTIMATED: a few hundred MiB for a few minutes). Step 8b measures it.
  The backup's container and the unit run with an OOM score of 1000, so the kernel kills them,
  never `mysqld` (from the independent review of the code).
* Bad, because a full backup a day, locked 90 days, only grows: the database is small today
  (measured in step 8b).
* Bad, because the job copies Kolla's container invocation: a Kolla upgrade that changes it must
  be followed (checked against `roles/mariadb/tasks/backup.yml` at every bump of kolla-ansible).

### Confirmation

* `reconfigure -t mariadb` does not restart MariaDB (its container's start time is unchanged).
* A first run by hand writes a backup, which `restic snapshots` lists, and healthchecks.io gets
  the ping.
* A restore test outside the live database: the backup is restored from S3, then extracted and
  prepared (`mbstream -x`, `mariabackup --prepare`) in a throwaway container, which must succeed.
* The lowest `MemAvailable` of `os-ctl01` during the run is recorded.
* The role's second run reports `changed=0`.

## Updates

* 2026-12-06 (P2 step 8b): **confirmed.**
  * `reconfigure -t mariadb` left MariaDB's start time unchanged.
  * The first run by hand wrote a backup, listed by `restic snapshots`, and healthchecks.io got
    the ping; the scheduled run of 02:30 UTC succeeded too.
  * The lowest `MemAvailable` of `os-ctl01` over the 24 hours that held the first scheduled run
    was 1 123 MiB (8 GiB then; ADR-0061 gave it 9 GiB the same day).
  * The restore test outside the live database passed: the newest backup, streamed from S3 to a
    throwaway container on `os-cmp01`, extracted and prepared (`completed OK!`, 108 MiB). Three
    changes from the first runbook (runbook `backups.md`): `restic --no-lock`, since a lock file
    in the Object Lock bucket would stay 90 days; the newest backup by its epoch, not its name;
    the image by tag behind a `mariabackup --version` check, since quay.io no longer served the
    live image's digest.
  * The role's second run reported `changed=0`.
* 2026-12-06: the dry run of the backup roles failed on a node without the download cache
  (`get_url` in check mode); both roles skip the download in that case (#144).
* 2026-12-06: commands that passed a private file as `-e @~/akasha-private/<file>` attached that
  file to the AI assistant's session, which reads every `@<path>` after a space, pasted terminal
  output included. They now quote it, `-e "@$HOME/akasha-private/<file>"` (#145; rule in
  `CLAUDE.md`).

## More Information

* Kolla-Ansible at the pinned commit: `ansible/roles/mariadb/tasks/{backup,config,register}.yml`,
  `ansible/roles/mariadb/templates/backup.my.cnf.j2`, `ansible/group_vars/all/mariadb.yml`,
  `doc/source/admin/mariadb-backup-and-restore.rst`.
* Kolla `stable/2026.1`: `docker/mariadb-server/backup.sh`, `Dockerfile.j2`.
* Related: ADR-0022, ADR-0042, ADR-0048, ADR-0049, ADR-0050, ADR-0054, ADR-0060, ADR-0061; open
  questions A1, A12.
