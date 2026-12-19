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

They log in to OpenStack with the credential `k3s-cloud`. If OpenStack is down, running applications
go on; only new requests wait.

Decisions: [ADR-0010](../adr/0010-kubernetes-on-openstack.md),
[ADR-0076](../adr/0076-k3s-link-to-openstack.md).
