# The VMs of the K3s cluster

* **Server** (one): the brain. It holds the cluster's database and decides what runs where.
* **Workers** (two): they run the applications. They never share a compute, so losing one compute
  leaves a worker.
* **`kubectl`**: the owner's remote control; it talks to the server on port 6443.

## The way in

The VMs have private addresses, `192.168.10.x`, that the laptop cannot reach. The server also gets a
**floating IP**, an address of `10.20.0.x` that OpenStack forwards to it. Since ADR-0079 each worker
has one too, for the home node's monitoring only (port 9100): SSH still goes through the server
(`ssh -J`).

## The disks

* The **system disk** (Debian, K3s) is on the compute that runs the VM: fast, lost with the compute,
  and made again from code.
* The **applications' data** is on Cinder volumes, network disks kept by OpenStack: a volume survives
  its VM and can be attached to another.

## Why the cluster waits for OpenStack

Every node gets an identity that can never be changed, like a badge. K3s could write its own
(`k3s://…`), which OpenStack would not recognise. So the nodes are told to wait for OpenStack's
([kubernetes-basics.md](kubernetes-basics.md), "The interpreters"). Until then they are `Ready` but
marked "not initialised", and CoreDNS, the cluster's phone book (a service's name → its address), is
`Pending`: waiting, not broken.

## A trap in the provider

A new Debian image in the code looks like a small change, "1 to change, 0 to destroy", but the VM is
**reinstalled and its disk wiped**. The stack ignores image changes; a VM is replaced on purpose, one
at a time.

Decisions: [ADR-0010](../adr/0010-kubernetes-on-openstack.md),
[ADR-0074](../adr/0074-k3s-vms-disks-access-and-first-apply.md).

## An upgrade

K3s is one program. An upgrade replaces it on each node, then restarts it: the server first, then the
workers. The applications' containers are not children that die with it: they keep running while K3s
restarts, and K3s finds them again when it is back. What stops for a few seconds is the API, the
server's front desk: `kubectl` gets no answer (`000`), then "not ready yet" (`503`), then the usual
"who are you?" (`401`) of a working API that has not been given a login. On the lab: about 12 s.

Before an upgrade, a snapshot of etcd goes off-site ([backups.md](backups.md)): going back to the old
version means restoring a snapshot taken with it.
