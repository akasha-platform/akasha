# Backups: a snapshot, then a copy elsewhere

The cluster's state (what runs, where, with which settings and Secrets) lives in **etcd**, the server's
database. Backing it up takes two programs, each doing one job.

```
        VM k3s-server-1 (on insa)                                AWS (Paris)
┌──────────────────────────────────────────────┐
│  etcd ──K3s──► directory of snapshots        │ ──restic──►  repository k3s/
│                (the 5 newest)                │  encrypted   (kept at least 90 days)
└──────────────────────────────────────────────┘
   lose this VM = lose etcd and its snapshots                  still there
```

| | K3s | restic |
|---|---|---|
| Job | Reads the running etcd, writes one consistent file | Encrypts that file and sends it to AWS |
| Where the result is | The server's disk | The bucket on AWS |
| How long | 5 snapshots, about two and a half days | At least 90 days; nobody can delete them |
| Saves us from | A mistake inside the cluster | The loss of the server, its disk, or `insa` |

## Why not one of them alone

* **K3s alone**: the snapshots sit next to the database. Losing the VM loses both.
* **restic alone**: restic copies files; it does not understand etcd. A file copied while etcd writes to
  it can be broken. K3s knows when the database is consistent and writes the snapshot then.

OpenBao and MariaDB are backed up the same way: the program writes a consistent file, restic takes it
away ([runbooks/backups.md](../runbooks/backups.md)).

## What restic adds to a plain copy

* **Encryption before it leaves**: AWS sees only unreadable data. The password is on the server and in
  the laptop's backup.
* **Only what is new**: five snapshots of 9.8 MB took 7.2 MiB; the same file sent again takes nothing.
* **A check on the way back**: a damaged file makes restic fail. On the lab, a snapshot taken out of
  the repository had the same SHA-256 as on the server.

## A restore goes the other way

```
AWS ──restic──► snapshot file ──K3s, with the server's token──► etcd on a new server
```

The **server's token** is needed to restore a snapshot (K3s encrypts part of it with the token); it is
kept in OpenBao, not with the backups ([ADR-0077](../adr/0077-k3s-etcd-backup.md)). The restore is
rehearsed in step 4f-2.

## Two keys, not one

The cluster has two join tokens, like two keys to one building:
* the **server's token** is the master key: it also encrypts the cluster's own keys inside every
  snapshot, so a snapshot cannot be opened without it;
* the **agents' token** lets a worker in, and nothing else. The snapshot remembers it too: a new
  server that comes with another one refuses to start.

Both are in OpenBao, never next to the snapshots.

## Why a new server must not delete its own name

The snapshot remembers the old machine under the name `k3s-server-1`, with the old OpenStack ID, which
cannot be changed. Deleting that node the usual way also asks K3s to remove the machine from etcd,
and etcd has only one member: K3s refuses, and the deletion waits for ever. The runbook removes the
node's "wait for me" marker (its finalizer) instead: the old record goes, etcd stays, and the server
registers again under its new ID.
