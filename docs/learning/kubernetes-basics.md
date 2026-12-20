# Kubernetes in a few words

## The cluster

Three machines that K3s turns into one team: the **server** manages, the **workers** work. We do not
say "run NovaShop on machine 2" but "run NovaShop, always two copies"; the server picks the machines,
and starts a copy elsewhere when one dies.

## Manifest, chart, Helm

| Word | What it is | Like |
|---|---|---|
| **Manifest** (YAML) | a request to the cluster: run this program, on these machines, with these rights | a filled-in form |
| **Chart** | the set of manifests a program needs, written by its author, with blanks | a pack of printed forms |
| **Values** | what we put in the blanks | our name and address |
| **Helm** | the program that fills the blanks and hands the forms in; then its work is over | a clerk |

Helm is to Kubernetes what `apt` is to Ubuntu. K3s has Helm inside: we leave a note on the server
("install this chart, with these values") and K3s does it, again if the cluster is rebuilt.

## The interpreters

K3s runs anywhere, so it does not speak any cloud's language. Two programs translate, day and night,
inside the cluster:

```
application: "I need 5 GB" ──► Kubernetes ──► interpreter ──► OpenStack: volume created, attached
```

* the **cloud controller manager** gives each node its identity and asks for load balancers;
* the **CSI driver** asks for volumes and attaches them to the right machine.

The identity is needed because the same machine has two names: `k3s-worker-1` for Kubernetes, a long ID
for OpenStack. "Attach this disk to k3s-worker-1" means nothing to OpenStack until Kubernetes knows the
ID. It never changes while the machine lives (reboot, resize, migration); a machine created again under
the same name is another one, and must register again.

## A disk that follows its program

A pod is like a hotel guest: it can be started again in another room, and what it left in the first one is
gone. Data that must stay goes on a volume, a disk of its own in OpenStack:

```
pod on worker 1 ──writes──► [volume] ──unplugged from worker 1, plugged into worker 2──► pod on worker 2 reads it
```

| Word | What it is | Like |
|---|---|---|
| **PVC** (claim) | "I need 5 GB" | an order form |
| **StorageClass** | the kind of disk and its rules: deleted with the claim, can grow | the line in the catalogue |
| **PV** | the disk that was delivered | the delivered item |

The CSI driver has two parts. The **controller**, one copy on the server, asks OpenStack to create, plug,
unplug and delete; it needs the credential. The **node part**, on each machine, formats the disk and puts it
in the pod; it does not, so the workers, where the applications run, do not have it.

A volume is not a backup: all of them are on one disk of `insa`.

## When OpenStack is down

The interpreters log in to OpenStack with the credential `k3s-cloud`. If OpenStack's APIs are down, running
applications go on; only new requests wait. If the machine `os-ctl01` itself is down, applications with a
volume stop too: their disks are in it.

Decisions: [ADR-0010](../adr/0010-kubernetes-on-openstack.md),
[ADR-0076](../adr/0076-k3s-link-to-openstack.md).
