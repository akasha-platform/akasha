---
status: accepted
date: 2026-12-19
decision-makers: dhuy21
---

# Installing K3s: the official collection with a pinned K3s, and a first level of hardening

## Context and Problem Statement

Step 4d installs K3s on the VMs of [ADR-0074](0074-k3s-vms-disks-access-and-first-apply.md).
[ADR-0010](0010-kubernetes-on-openstack.md) chose the collection `k3s.orchestration`, pinned by
commit. Reading its version 1.3.0 (VERIFIED in the source) showed two limits:
* it downloads the current install script from `https://get.k3s.io` and runs it as root, without
  a checksum;
* it runs that script at every run and always reports `changed`, so "a second run changes nothing"
  cannot be read from Ansible's recap.

How much of K3s' security settings to turn on from the first day was open too.

Goals served (architecture overview §0): security, and the cluster in which CI/CD will run. No
goal is left; ADR-0010 is kept.

## Considered Options

* **Installation:** **the official collection** · a role of our own.
* **Hardening:** secrets encryption only · **a middle level** · all of K3s' CIS guide.

## Decision Outcome

Chosen by the owner on 2026-12-19 (the options in bold).

* **The collection** comes from git, at the commit of its tag 1.3.0 (it is not on Galaxy).
* **What it runs is pinned.** It downloads nothing when the wanted K3s is already installed. The
  role `k3s_node` therefore installs the binary and the install script of the same release first,
  both checked against a SHA-256 in the repository. The collection is used as it is.
* **One cluster configuration**, in `inventories/lab/group_vars/k3s_cluster.yml`:
  * etcd (`cluster-init`), the server's taint, and no Traefik, ServiceLB, local storage or built-in
    cloud controller, as ADR-0010 decided;
  * nodes wait for OpenStack's cloud provider (`cloud-provider=external`) from the start: a node's
    `providerID` cannot be changed afterwards.
* **Two join tokens.** The workers join with an agent token made on the server: by default they
  would hold the server's, which is an admin's credential. The server's token also encrypts the
  cluster's keys in etcd; a copy goes to OpenBao for the restore (step 4f).
* **The middle level of hardening:**
  * Secrets encrypted in etcd, with `secretbox` (the default `aescbc` is the weaker provider
    according to Kubernetes' documentation);
  * an audit log: who did what, never a request's content; 30 days, 1 GB at most;
  * `protect-kernel-defaults`;
  * Pod Security Standard `baseline` enforced in every namespace but `kube-system`, `restricted`
    as a warning.
* **The admin's kubeconfig** goes to the laptop only, `~/.kube/akasha.yaml`, mode 600. The API's
  name is `k8s.akasha.internal`, the server's floating IP in the laptop's `/etc/hosts`.

### Consequences

* Good, because nothing unverified runs as root, and upgrades change three values in one file.
* Good, because a stolen worker does not give the cluster's admin token.
* Bad, because a second run reports three `changed` tasks (the install script on each kind of node,
  the workers' token line). K3s is not restarted: the proof is its start time, not the recap.
* Bad, because add-ons of P5 that need host access must label their namespace.
* Bad, because until step 4e CoreDNS and metrics-server stay `Pending`: they do not tolerate the
  taint `uninitialized` that the cloud provider removes.
* Compared with the industry: the collection is the common way to install K3s with Ansible, usually
  with its download as it is; pinning is stricter. `baseline` is looser than the CIS guide
  (`restricted`) and stricter than the default of managed clouds (nothing enforced).

### Confirmation

Before the lab, on two throwaway VMs on the laptop (the lab's Debian image, K3s v1.37.3): an
install from zero in 44 s; a second run without a restart; a changed policy restarts the server
only; both nodes `Ready` after a reboot; pods of the two nodes reach each other; a pod on the
host's network refused; a Secret's value found neither in etcd's files nor in the audit log; no
token in Ansible's output.

That test also found that a **K3s agent never reports its start to systemd** before the cloud
provider has initialised the node, which blocked the collection for ever: the workers' unit uses
`Type=exec` until step 4e (`group_vars/k3s_workers.yml`).

On the lab: runbook [k3s.md](../runbooks/k3s.md), with the check left from step 4c: 6443 open from
the laptop and closed from the bastion.

## More Information

* The collection: https://github.com/k3s-io/k3s-ansible/tree/1.3.0
* K3s tokens: https://docs.k3s.io/cli/token
* K3s' CIS hardening guide: https://docs.k3s.io/security/hardening-guide
* Encryption providers: https://kubernetes.io/docs/tasks/administer-cluster/encrypt-data/
* Pod Security Standards: https://kubernetes.io/docs/concepts/security/pod-security-standards/
* Related: ADR-0010, ADR-0022, ADR-0074; open question B1.

## Updates

* 2026-12-19 (owner's choice): the first install uses **v1.37.3** (2026-12-02), the version tested
  before the lab; v1.37.4 (2026-12-16) is inside the release cooldown (ADR-0022) until 2026-12-22.
  The upgrade to it then tries the upgrade path while the cluster is empty.
* 2026-12-19 (P4 step 4d done on the lab):
  * The three nodes are `Ready` in v1.37.3; the playbook's checks pass (encryption, distinct
    tokens, audit log, `baseline`); a second run keeps K3s' start times.
  * `kubectl` works from the laptop. 6443 is open to it and closed to the bastion and the home
    node, now that the API listens: the check left from step 4c.
  * A pod on each node reaches the three pods (nine answers out of nine): the security group's
    8472/UDP is right.
  * Memory used without any workload: 706 MiB of 1 974 on the server, about 355 of 2 979 on a
    worker; `insa` keeps 7 102 MiB available (9 822 before). For B1.
  * The server's token is in OpenBao, `kv/k3s/server-token`, identical to the server's file.
* 2026-12-19 ([ADR-0076](0076-k3s-link-to-openstack.md)): the cloud provider is installed before the
  workers join, so their unit goes back to K3s' own `Type=notify`.
* 2026-12-22 (upgrade to v1.37.4, PR #235): rehearsed on throwaway VMs, then run on the lab after an
  etcd snapshot sent off-site (ADR-0077):
  * The playbook restarts the server, then both workers. The API did not answer for 1.3 s, then
    answered "not ready" for 11 s (2.5 s in all on the throwaway VMs). CoreDNS and metrics-server
    kept their containers. The cloud provider and the CSI controller, both on the server, restarted
    once or a few times while the API was away (INFERRED: they lose their leader lease), then ran.
  * A second run keeps K3s' start times. It still reports changes: the collection always runs
    the install script and rewrites the agents' token line.
  * Found on the way (VERIFIED): the collection writes IP forwarding to `/etc/sysctl.conf`, which
    Debian 13 no longer reads at boot (release notes, 5.1.15). IPv4 does not depend on it, because
    K3s sets it at every start (`pkg/agent/syssetup`); IPv6 forwarding is lost after a reboot, so
    the next run reports a change on a node that rebooted (worker 1, cut in step 4e-3). No effect
    on this IPv4 cluster.
* 2026-12-23 (step 4f-2, chosen by the owner): **the agents' token goes to OpenBao too**,
  `kv/k3s/agent-token`, next to the server's. An etcd snapshot records it: on a new server, the role's
  fresh agents' token made K3s refuse every start after the restore (`cred/passwd newer than
  datastore`), on throwaway VMs. Put back before K3s is installed, it lets the restored server start
  and the workers join unchanged. K3s' documentation names only the server's token; teams that rebuild
  clusters from code usually keep every join token in their secret store (INFERRED).
