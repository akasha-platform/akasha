---
status: accepted
date: 2026-12-18
decision-makers: dhuy21
---

# The K3s VMs: root disks on the computes, the API through the tailnet, the first applies by hand

## Context and Problem Statement

P4 creates the VMs of the K3s cluster in the project `k8s`
([ADR-0010](0010-kubernetes-on-openstack.md), [ADR-0066](0066-l2-openstack-resources.md)): one
server and two workers; the CI node waits for P5 (open question B28). Three points were open:
* **The root disks** (open question B8): on the computes, or on Cinder volumes. Cinder's LVM back
  end lives on `os-ctl01` alone and serves its volumes over iSCSI; the project's quota is 100 GiB.
  With it, how an instance gets its metadata (SSH key, name).
* **The way in.** The VMs sit on `k8s-net` (`192.168.10.0/24`), behind a router with SNAT: nothing
  outside reaches them. Ansible needs SSH (22) and the owner's `kubectl` the Kubernetes API (6443).
* **Who applies L3.** [ADR-0068](0068-ci-pull-based-tofu-agent.md) gives L3 to the CI agent, which
  knows one OpenStack credential today, `tofu-l2`'s.

## Decision Drivers

* Maintenance of `os-ctl01`, which is regular, must not stop the cluster.
* A lost VM is rebuilt from code; only data on volumes and etcd's snapshots must survive.
* Nothing reachable from the Internet; few machines between the owner and a broken cluster.
* One new thing at a time while the cluster is first built.

## Considered Options

* **Root disks:** **local, on the compute** · Cinder volumes.
* **Metadata:** **the metadata service** · a config drive.
* **The way in:** **a floating IP on the server, open to the tailnet** · the same, open to the
  bastion only, with an SSH tunnel for `kubectl`.
* **L3's applies:** **by hand from the laptop first, the agent at the end of P4** · the agent from
  the first VM.

## Decision Outcome

Chosen by the owner on 2026-12-18 (the options in bold).

* **Root disks** come from the flavors (20 GiB each), on the compute that runs the VM.
  Applications' data stays on Cinder volumes.
* **Metadata** from Neutron's metadata service, without a config drive: Nova cannot block-migrate
  an instance that has one. Pods can reach that service too, so **the user data holds no secret**:
  Ansible brings K3s' join token over SSH.
* **One floating IP**, on the server. Its security group accepts 22 and 6443 from `10.255.255.1`
  only, the address behind which `insa` masquerades the tailnet. The tailnet's policy lets only
  the owner's laptop reach `10.20.0.0/24`. The workers have no floating IP: SSH goes through the
  server (`ProxyJump`; the key stays on the laptop).
* **L3 is applied from the laptop** in step 4c, as L2 was, and handed to the agent in a step of
  its own, 4h, with its own credential. P4 is done only then.

### Consequences

* Good, because a reboot of `os-ctl01` leaves the VMs running; only pods with a volume wait.
* Good, because the 100 GiB of Cinder stay for data, and etcd writes to a disk without iSCSI.
* Good, because `kubectl` and Ansible work with the bastion down.
* Bad, because a lost compute loses the disks of its VMs: they are created again, and the server
  comes back from a snapshot of etcd (step 4f tests it).
* Bad, because a live migration copies the disk, so it takes longer.
* Bad, because a user with a shell on `insa` reaches 22 and 6443 too (same address); they still
  need the owner's SSH key or a client certificate.
* Bad, because until step 4h no pull request gets a plan of L3 and no drift of it is reported.
* Compared with the industry: Cluster API's OpenStack provider and Magnum boot nodes from the
  flavor's disk unless told otherwise, Kubespray offers both. Boot volumes pay off with
  replicated storage, which the lab has not. A private API endpoint behind a VPN is usual; going
  through a bastion as well is stricter than what is chosen here.

### Confirmation

In step 4c:
* the VMs have no volume and no config drive, and the two workers run on different computes;
* from the laptop, SSH to the server, and to a worker through it; from the bastion and the home
  node, 22 and 6443 on the floating IP stay closed;
* the address the security group sees is `10.255.255.1` (INFERRED until then).

In step 4g: a reboot of `os-ctl01` leaves the nodes `Ready`, and the server is live-migrated.

## More Information

* Nova, block migration and config drives:
  https://docs.openstack.org/nova/latest/admin/configuring-migrations.html
* Magnum, `boot_volume_size` (default 0): https://docs.openstack.org/magnum/latest/user/index.html
* Cluster API Provider OpenStack, "Boot From Volume":
  https://github.com/kubernetes-sigs/cluster-api-provider-openstack/blob/main/docs/book/src/clusteropenstack/configuration.md
* Kubespray, `*_root_volume_size_in_gb` (0 for ephemeral storage):
  https://github.com/kubernetes-sigs/kubespray/tree/master/contrib/terraform/openstack
* etcd and disk latency: https://etcd.io/docs/v3.5/op-guide/hardware/
* Already seen in the lab: a live migration with a volume attached, and the metadata service
  ([ADR-0065](0065-openstack-node-firewall.md) Updates).
* Related: ADR-0010, ADR-0028, ADR-0066, ADR-0068, ADR-0072; open questions B1, B28.

## Updates

* 2026-12-19 (P4 step 4c, plan approved by the owner): the stack `l3-k8s`.
  * **Between the nodes, only the ports K3s documents** (owner's choice, over opening everything
    between them as the OpenStack nodes do, ADR-0065): 6443 to the server, 8472/UDP (Flannel) and
    10250 (kubelet) between all, 22 from the server to the workers. Cluster API's OpenStack
    provider also opens port by port. The cost: a component that listens on a node may need a
    rule of its own.
  * **A new image is ignored.** The provider 3.5.1 answers it with a Nova rebuild, planned as an
    update in place (VERIFIED in its source): the three root disks, etcd included, would be wiped
    under "0 to destroy". A VM is replaced on purpose, one at a time.
  * The workers' server group is hard (`anti-affinity`, ADR-0010): a worker cannot be migrated to
    the other compute, where 6 GiB of workers would not fit anyway (ADR-0055).
  * Fixed addresses on `k8s-net` (`.11`, `.21`, `.22`); Neutron picks the floating one, since
    choosing it takes the role `manager`. No user data at all.
* 2026-12-19 (P4 step 4c done on the lab): 18 resources applied by hand, a second plan empty.
  * No volume, no config drive; the workers run on different computes, the server next to
    `k3s-worker-1`.
  * The server sees the laptop as `10.255.255.1` (was INFERRED). SSH works to the server, and to
    both workers through it; the bastion and the home node are refused on 22. 6443 is closed to
    them too, but nothing listens there yet: to be tested again in step 4d.
  * From the server (floating IP) and a worker (the project router's address), the public API VIP
    answers on 5000, 8774, 8776, 9696 and 9876, and not on 443, 6080, 9292 and 22: the router's
    rule of step 4b is proven.
  * Memory before K3s: 269 MiB used on the server, 261 on a worker; `insa` went from 12 271 to
    9 822 MiB available (ADR-0069).
* 2026-12-26: each worker gets a floating IP too, for the home node's scrapes of its node exporter (9100 from the tailnet only, no new SSH path): [ADR-0079](0079-k3s-vms-in-the-home-monitoring.md), which departs from "one floating IP, on the server".
* 2027-01-02 (P4 step 4g-2c, the server live-migrated; plan approved by the owner, reviewed
  independently): `k3s-server-1` from os-cmp01 to os-cmp02, then back, with
  `infra/scripts/live_migrate.py` in a Kolla session. Only the admin may choose the destination
  (`os_compute_api:os-migrate-server:migrate_live:host` is `role:admin`, Nova stable/2026.1), so the
  project's credentials cannot.
  * Before: os-cmp02 had 4356 MiB available and the server's QEMU 2053 MiB RSS on os-cmp01, so it
    kept about 2.3 GiB (the go/no-go was 300 MiB: the computes have no swap, and their OOM killer
    would take the largest QEMU, the worker already there). Placement: 5120 of 5239 MiB after it.
    Block migration (local disks): 2 GiB of memory and the 4.64 GiB qcow2 overlay; the backing file
    was cached on both computes.
  * Each way about 30 s from the request to the end (32 s there, 30 s back), migration `completed`,
    the destination never below 2216 MiB available, `insa` never below 6434 MiB.
  * The API, probed every 0.2 s: from worker 2 to the server's address, at most 1.4 s without an
    answer there and none back; from the laptop through the floating IP, at most 2.8 s there and
    1.2 s back; `/readyz` with the owner's kubeconfig, at most 2.9 s and 0.6 s. These are the time
    from the last answer to the next one, so upper bounds. The floating IP's path takes longer: its
    traffic enters at the new compute once OVN moved it (INFERRED). Two gaps of about 2 to 3 s on the
    laptop's paths only, before the migration started, came from the laptop's link to the lab.
  * K3s kept its process (`MainPID` and start time unchanged), no etcd line about a slow disk or a
    lost lease, no OOM on either compute or on `insa`, the nodes `Ready`, the clock 6 to 8 µs off
    after chrony's next polls (ADR-0080).
  * Nova reported no progress of the memory copy until the last seconds (`memory -`): the disk
    went first, then the memory in a few seconds.
  * The stream travels in clear on the management network, the guest's memory and disk included,
    etcd's Secrets with them (libvirt over TCP, `live_migration_with_native_tls` off): open
    question B36.
  * The workers still cannot be moved (hard anti-affinity with two computes).
