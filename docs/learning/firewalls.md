# The firewalls on a path

A packet from a K3s VM to OpenStack's API meets two firewalls, and both must let it in:

```
K3s VM ──► router (the gate of the estate) ──► os-ctl01 (the door of the house) ──► API
```

If one is configured wrongly, the other still blocks. Both open the same five ports, on one
address: Keystone 5000 (log in), Nova 8774 (attach a disk), Cinder 8776 (create a disk), Neutron 9696
(networks), Octavia 9876 (load balancers). SSH, OpenBao and Horizon stay closed to the VMs.

The VMs have a third kind: OpenStack's **security groups**, rules attached to a VM's port.

## What "closed" proves

A port looks closed for two reasons: a firewall refuses us, or no program listens behind it. Only a
port that someone else can open proves the firewall. SSH on the K3s server: the laptop gets in, the
bastion does not, so the rule works. The Kubernetes port proved nothing before K3s ran.

## Loading rules without locking ourselves out

Ansible loads a new rule set "commit confirmed":

1. save the old rules, start a 180-second timer that restores them;
2. load the new rules;
3. connect again over a new SSH connection;
4. it works: stop the timer and keep the rules. It does not: the timer brings the old ones back.

This proves SSH only, so each change is followed by checks of everything else. The laptop's network
must be good during the run: no packet lost, answers below 500 ms.

Decisions: [ADR-0037](../adr/0037-router-firewall-and-forwarding.md),
[ADR-0065](../adr/0065-openstack-node-firewall.md).
