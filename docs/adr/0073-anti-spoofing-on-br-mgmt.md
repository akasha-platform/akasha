---
status: accepted
date: 2026-12-18
decision-makers: dhuy21
---

# Anti-spoofing on `br-mgmt`: libvirt network filters on the router, the bastion, `core` and the runner

## Context and Problem Statement

Seven VMs share the layer 2 of `br-mgmt`. Rules that decide who may do what there trust a source
address: the OpenStack nodes accept everything from one another
([ADR-0065](0065-openstack-node-firewall.md)), OpenBao binds the runner's AppRole and tokens to
`10.10.0.13` ([ADR-0070](0070-runner-identities-approle-and-roles-anywhere.md)) and the operator's
password to the bastion ([ADR-0050](0050-bastion-ssh-certificates-from-openbao.md)). Nothing
checks that a frame comes from the VM it names: root on any of the VMs can take another's address
(was open question B23).

What that gives: Kolla opens OVN's northbound database with `ptcp:6641:0.0.0.0`, without TLS or a
password (VERIFIED, Kolla-Ansible stable/2026.1, `ansible/roles/ovn-db/tasks/bootstrap-db.yml`).
Whoever passes for a node can rewrite the cluster's networks and security groups. The runner
matters most, since it runs third-party providers; root on the bastion or `core` has other ways
to the nodes (the operator's password at its next use, the SSH CA).

## Decision Drivers

* Enforce it where the VM cannot change it: on the host, at the VM's port.
* Touch on `insa` only what serves akasha's VMs (ADR-0027); install nothing.
* Keep OVN's ports free (ADR-0008) and the router routing.

## Considered Options

* **A. libvirt network filters on the four VMs that are not OpenStack nodes.**
* **B. The same on the runner only.**
* **C. A separate bridge for the three nodes.**
* **D. Document the risk.**
* Rejected before the choice: permanent neighbour entries on the nodes. A forged MAC address moves
  the bridge's forwarding entry to the attacker's port, so the answers follow (INFERRED from
  `net/bridge/br_input.c`, Linux 6.12).

## Decision Outcome

Chosen by the owner on 2026-12-18: **A**.

* **Runner, bastion, `core`**: libvirt's own filter `clean-traffic` with the VM's address. The VM
  sends only with its MAC address, its IPv4 address and ARP for it (and DHCP requests from
  `0.0.0.0`); IPv6 and other protocols are dropped both ways (the lab has none).
* **Router, NIC on `br-mgmt` only**: a filter of akasha, `akasha-router-mgmt` (role
  `host_nwfilter`), since the router forwards packets of other sources. Among the addresses of
  `10.10.0.0/24` it may send only as `10.10.0.1`; its ARP announces only its own three addresses.
* **The three nodes**: no filter. OVN sends with addresses the NIC does not own, and the cluster
  trusts itself.

OpenTofu attaches the filters (`filter_ref` in the module `libvirt-vm`), so libvirt installs them
at every start of the VM. The provider (0.9.9) has no resource for a filter, hence the Ansible role.

This is what clouds do by default: EC2's source/destination check and Neutron's port security are
on unless turned off; Proxmox's firewall, once enabled, filters MAC addresses by default and IP
addresses as an option.
Production adds a separate management network and TLS between the services; Kolla has no TLS for
OVN's databases.

### Consequences

* Good, because taking over one of the four VMs no longer gives the addresses of the others or of
  the nodes.
* Good, because the filters live in the VMs' definitions: no unit, no script.
* Bad, because libvirt writes the rules in `insa`'s table `bridge nat`, outside `inet akasha`.
  They match only the ports of these VMs; the owner accepted it (ADR-0027).
* Bad, because a new address on one of these VMs must be added to its filter first.
* Bad, because the provider cannot add a filter to a running VM: it restarts it, and `core` must be
  unsealed. A filter added with `virsh` does not show in the plan, which keeps only the fields the
  state already has (VERIFIED, provider 0.9.9, `convert.go.tmpl`).
* Bad, because a compromised router can still send as any address outside `10.10.0.0/24`, the
  tailnet's `10.255.255.1` included: it forwards them rightfully.
* Bad, because the filters fail open if `insa`'s rule set is flushed: libvirt still lists them
  (runbook [network-filters.md](../runbooks/network-filters.md), "Check").
* Neutral: root on `insa` or on a node is out of scope.

### Confirmation

* Before any VM: both filters tried in a container with insa's version of libvirt
  (11.3.0-3+deb13u3) on a bridge with three namespaces: 19 crafted frames, all delivered without
  the filters; with them every legitimate one passed and every forged one was dropped (2026-12-18).
* On the lab, per VM: an unused address of `10.10.0.0/24` added to the VM gets answers before the
  filter and none after; the VM's services work; a second plan shows no change.
* `lab-health.sh` passes, with its check that the four filters are in place.

## Updates

* 2026-12-18 (B23): **confirmed, applied on the four VMs** (#212), in the order runner, bastion,
  router, `core`; each restarted once, and each second plan showed no change.
  * Three pings from an unused address of `10.10.0.0/24`: 3 answers without the filter, 0 with it,
    on each VM; its own address always got 3. On the bastion, "with it" was measured with the same
    filter added by hand.
  * The runner reused the address `10.10.0.99` before the bastion did, and the bastion's first
    test got no answer even without a filter. `core` probably still had the address at the
    runner's MAC address (INFERRED); a new address for each test gave the expected results.
  * The router, tried live then restarted: DNS, the Internet and NTP from the bastion, its address
    on `br-ext`, and SSH from the tailnet to the seven VMs worked before and after, also once its
    neighbour table was flushed.
  * `core`: the data disk mounted, OpenBao unsealed, answering the bastion and the runner.
  * `insa`'s table `bridge nat` holds the four jumps; `lab-health.sh` passed its 42 other checks.
    Its two failures, the home node's targets and alerts, predate the change: the home node had
    not reached `insa` since 2026-12-17 23:50 (Paris), about ten hours before the first restart.

## More Information

* libvirt network filters: https://libvirt.org/formatnwfilter.html
* EC2 source/destination checks: https://docs.aws.amazon.com/vpc/latest/userguide/work-with-nat-instances.html
* Neutron port security: https://docs.openstack.org/api-ref/network/v2/
* Proxmox VE firewall: https://pve.proxmox.com/pve-docs/chapter-pve-firewall.html
* Related: ADR-0008, ADR-0027, ADR-0033, ADR-0050, ADR-0065, ADR-0070.
