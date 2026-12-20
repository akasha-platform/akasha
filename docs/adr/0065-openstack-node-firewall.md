---
status: accepted
date: 2026-12-07
decision-makers: dhuy21
---

# Host firewall of the OpenStack nodes: the cluster trusts itself, the rest is filtered

## Context and Problem Statement

Kolla-Ansible sets no host firewall on the OpenStack nodes, and Docker adds no rule
([ADR-0054](0054-first-openstack-deployment.md); open question B18). Every Kolla container uses
the host's network (`network_mode: host`, VERIFIED: Kolla-Ansible
`ansible/module_utils/kolla_docker_worker.py`), so each service listens on the node itself, often
on the management address and sometimes on all addresses: MariaDB and Galera, RabbitMQ and
Erlang's distribution, OVN NB (`0.0.0.0:6641`) and SB, the SB relay, memcached, ProxySQL's admin,
`keystone_ssh`, tgtd's iSCSI portal on `os-ctl01`; libvirt over TCP without TLS (16509), QEMU's
migration ports and `nova_ssh` on the computes.

The edge router filters what crosses it, not what stays on `br-mgmt`. The bastion, `core` and
the router share that layer-2 network with the three nodes, and the tailnet reaches it through
`insa`'s subnet routing (seen as `10.255.255.1`). Any of them reaches every service above.

A survey of the three nodes (2026-12-07) found no firewall, only Docker's empty `ip6 nat` and
`ip6 filter` tables, no Linux bridge, `ip_forward=0`, and the connections Kolla's source
predicts: the computes reach `os-ctl01` directly on 5672, 6641, 16641 and 3260, and through the
internal VIP on the API ports; the home node's Prometheus scrapes the exporters; everything
else is the controller talking to itself.

## Decision Drivers

* Block the stateful back ends (database, queue, OVN, iSCSI, libvirt) from every host outside the
  cluster.
* Never break Kolla's own traffic, whose ports change between releases (migration, VNC, iSCSI,
  BFD inside Geneve, the SB relay's port derived from its group).
* Touch only akasha's table: Docker keeps its own tables on these nodes.
* No lockout: the owner reaches the nodes only through SSH and the serial console.

## Considered Options

* **A. A full matrix**: each port open to the exact sources that use it, between the nodes too.
* **B. The cluster trusts itself, the rest is filtered**: the three nodes accept everything from
  one another; every other source gets only what it needs.
* **C. No host firewall**: rely on the router and the lab's ranges.

## Decision Outcome

Chosen by the owner on 2026-12-07: **B**, in a role `os_node_firewall` (playbook
`openstack-nodes.yml`, tag `firewall`), loaded by the role `nft_commit` in its `table` scope
([ADR-0037](0037-router-firewall-and-forwarding.md), [ADR-0058](0058-home-node-base.md)):
only `table inet akasha` is replaced, never the whole rule set; a new rule set is confirmed
only once Ansible reconnects over a new SSH connection, otherwise a timer restores the previous
one after 180 seconds; `akasha-firewall.service` loads it at boot before the network.

The input chain drops by default; there is no forward chain (nothing is routed: `ip_forward=0`,
no Linux bridge) and no output filtering. In order:
1. loopback: a node's traffic to its own address or to a VIP it holds arrives on `lo`;
2. **the cluster**: everything from the three nodes' management addresses, and Geneve (UDP 6081)
   on `tun` from `10.30.0.0/24`. These come before the connection-tracking rules, so that
   conntrack never judges traffic inside the cluster;
3. IPv6 dropped (the lab has none), invalid packets dropped, established and related accepted,
   ICMP errors accepted;
4. ping from `10.10.0.0/24` and the tailnet;
5. SSH from the bastion and the tailnet (the sources `nft_commit` checks Ansible's own
   connection against);
6. on the VIPs only, from the bastion and the tailnet: Horizon (80, 443), Keystone, Nova,
   Cinder, Placement, Glance, Neutron, Octavia and noVNC (6080);
7. from the tailnet (the home node's Prometheus, ADR-0059): each node's exporters, and the
   OpenStack exporter on the internal VIP;
8. broadcast and multicast dropped silently; any other packet logged (5 per minute) and dropped.

Not opened outside the cluster: ProxySQL (3306, 6032, 6132, 6133), RabbitMQ's management,
HAProxy's stats and monitor ports, the metadata API (8775), Octavia's health manager (UDP 5555;
no amphorae), LLMNR, `keystone_ssh` (8023), and the computes' libvirt, migration, `nova_ssh` and
VNC ports. Instances (`10.20.0.0/24`) do not reach the APIs today, since the router does not
route `ext` to `mgmt`; P4 opens both together when the cluster's cloud provider needs them.

The rule set goes on one node at a time, the computes first, each followed by the health check;
then a smoke test including a live migration between the computes (owner's choice), and tests
that the back ends no longer answer the bastion or `core`.

### Consequences

* Good, because a process on the bastion, `core`, the router or `insa` can no longer open the
  database, the queue, OVN's databases, the iSCSI portal or libvirt.
* Good, because nothing inside the cluster is filtered: a port Kolla adds or moves keeps
  working.
* Good, because a wrong rule set cannot lock the owner out (commit confirmed), and Docker's
  tables are never touched.
* Bad, because **it does not stop a root user on a host of `br-mgmt` who forges a node's
  address** (ARP spoofing on the shared layer 2), nor a compromised router forging
  `10.255.255.1`: the rules trust source addresses. Anti-spoofing: ADR-0073 (was open
  question B23).
* Bad, because `10.255.255.1` is every process on `insa` as well as the tailnet
  (`host_vars/core.yml`): the ports opened to it (SSH, the APIs, the exporters) are open to the
  school's host too, as on the other lab VMs.
* Bad, because a failure to load the rules at boot leaves the node open without a firewall:
  `infra/scripts/lab-health.sh` checks that the table is loaded on each node.
* Bad, because commit confirmed only proves that SSH still works: a broken OpenStack flow is
  confirmed too, and must be caught by the checks after each node.
* Bad, because checks that reached ProxySQL from the bastion (runbook `openstack-deploy.md`,
  ADR-0053's Confirmation) now time out: they run on `os-ctl01` instead.

### Confirmation

* Before: the serial console of each node works (runbook `lab-vms.md`); `lab-health.sh` passes.
* Per node, computes first: the role's dry run, then its run limited to that node; the table
  loaded and confirmed; `lab-health.sh` passes; the network agents, compute and volume services
  are up; BFD is up between the gateway chassis; the drop log shows no source of the lab that
  should have been accepted.
* After the three: the smoke test (instances on both computes, SSH and ping from the bastion,
  metadata, a volume attached, the noVNC console, a live migration), and TCP connections from
  the bastion and `core` to the back ends (3306, 5672, 6641, 3260 on `os-ctl01`; 16509 on a
  compute) time out while the APIs on the VIPs answer.
* The drop log is read again after about 24 hours.

## Updates

* 2026-12-07 (B18): **confirmed, applied on the three nodes** (role `os_node_firewall`, #157),
  os-cmp02, os-cmp01, then os-ctl01, each `changed=10` then `changed=0` on a second run.
  * After each node: `lab-health.sh` passed (41 checks with the three firewalls), no logged
    drop, `ovn-controller` connected; on os-ctl01 keepalived did not restart and both VIPs
    stayed. Two `ct state invalid` packets (104 bytes) were dropped there, late TCP segments
    (INFERRED).
  * The compute and volume services and the six OVN agents stayed up. BFD was up between the
    gateway chassis (2 sessions each) once the smoke test's router had a gateway.
  * The smoke test passed: SSH and metadata, MTU 1500, ping through the floating IPs and across
    Geneve with 1500-byte packets, a volume over iSCSI, the noVNC console from the laptop, and a
    **live migration** of an instance with its volume attached from os-cmp01 to os-cmp02 in
    37 s, without a reboot and without a logged drop on any node.
  * The back ends no longer answer: from the bastion and `core`, 3306, 5672, 6641, 3260 and
    11211 on os-ctl01 and 16509 on os-cmp01 were closed (12 of 12), and logged as drops, while
    Keystone answered the bastion on the internal VIP (HTTP 300).
  * The drop log was **not** read again after 24 hours: the owner skipped that step. A source of
    the lab dropped by mistake would show in `journalctl -k | grep "akasha drop input"`
    (runbook `openstack-deploy.md`, "8. Host firewall").
  * Seen during the smoke test, unrelated to the firewall: after the live migration, Octavia
    showed the load balancer's members' status reversed (the running one `ERROR`, the stopped
    one `ONLINE`) while OVN's `Service_Monitor` and the traffic were right; open question B24 (closed in
    [ADR-0076](0076-k3s-link-to-openstack.md) Updates).
* 2026-12-09 (P3 step 3d-5b): a rule for the CI agent's runner (`10.10.0.13`): the public VIP
  `10.10.0.101` only, on the APIs' ports its jobs use (Keystone 5000, Nova 8774, Cinder 8776,
  Glance 9292, Neutron 9696, Octavia 9876); not Horizon, noVNC, Placement nor the internal VIP
  ([ADR-0071](0071-ci-agent-pull-request-plans.md) Updates).
* 2026-12-18 (P4 step 4b): `os-ctl01` accepts `10.20.0.0/24` on the public API VIP, on five ports,
  for the K3s cluster ([ADR-0066](0066-l2-openstack-resources.md) Updates).

## More Information

* Kolla-Ansible's security guide (firewalld for the external API ports only):
  https://docs.openstack.org/kolla-ansible/latest/user/security.html
* OpenStack Security Guide, networking services (isolate the management network):
  https://docs.openstack.org/security-guide/networking/securing-services.html
* OpenStack default ports: https://docs.openstack.org/install-guide/firewalls-default-ports.html
* Related: ADR-0008, ADR-0027, ADR-0037, ADR-0039, ADR-0053, ADR-0054, ADR-0058, ADR-0059;
  ADR-0073; open question B18.
