---
status: accepted
date: 2026-11-08
decision-makers: dhuy21
---

# Kubernetes: K3s on Nova with OpenStack integrations

## Context and Problem Statement

Kubernetes must run on OpenStack VMs within ~10–12 GB of guest RAM, host a full platform and
two environments, and integrate with the cloud like production clusters.

## Considered Options

* K3s 1 server + agents · K3s 3 servers · RKE2 · Talos
* Dev/prod as namespaces · vCluster · two clusters

## Decision Outcome

* **K3s v1.37.x** (pinned; installed with the `k3s.orchestration` collection pinned by commit):
  1 server with embedded etcd and scheduled snapshots to S3, 2 workers, 1 tainted CI node.
  Three servers on two hypervisors would not survive the loss of the host holding two members.
  RKE2 (4 GB minimum) and Talos (replaces the Ansible layer) were rejected for RAM/scope.
* Hard anti-affinity pairs: {worker-1, worker-2} and {server, ci}.
* OpenStack integration: cloud-controller-manager and Cinder CSI (chart 2.37.x;
  `--disable-cloud-controller`, `cloud-provider=external`; override the OCCM nodeSelector
  because K3s labels control-plane nodes with `"true"`), LoadBalancer via Octavia OVN provider.
* Flannel VXLAN; pod MTU = tenant MTU − 50. The tenant MTU itself is **open**: 1442 (default
  on a 1500 underlay) or ≈ 8942 (`path_mtu` 9000 on `br-tun`) — see `docs/open-questions.md`.
* The server carries `CriticalAddonsOnly=true:NoExecute`; OCCM and the Cinder CSI controller
  need a matching toleration in addition to the nodeSelector override.
* Dev and prod are namespaces with quotas, default-deny NetworkPolicies and separate
  CloudNativePG clusters; two clusters would double ~3.5 GB of system overhead (confirmed
  explicitly by the owner on 2026-11-09).
* Constraint: no KubeVirt or Kata inside the K3s VMs — they would become nested hypervisors and
  lose live migration.
* Root disks of K3s VMs (Cinder boot-from-volume vs local ephemeral, config drive vs metadata
  service) are open (`docs/open-questions.md` B8).
* `--secrets-encryption` enabled (etcd snapshots contain every Secret).

### Consequences

* Good, because PVCs, load balancers and node lifecycle use OpenStack APIs.
* Bad, because the single K3s server is a documented single point of failure, mitigated by
  tested snapshot restores.
* Bad, because BuildKit rootless requires a privileged-PSA build namespace (guarded by Kyverno).

## More Information

[research/05-kubernetes-on-openstack.md](../research/05-kubernetes-on-openstack.md)

## Updates

* 2026-12-18 ([ADR-0074](0074-k3s-vms-disks-access-and-first-apply.md)): the root disks are local
  to the computes, the metadata comes from the metadata service (was open question B8). The CI
  node is not created in P4; P5 decides whether it exists (open question B28).
* 2026-12-19 ([ADR-0075](0075-k3s-installation-and-hardening.md)): the collection is kept, at its tag
  1.3.0; the K3s it installs is pinned by checksum. The tenant MTU is 1500 (ADR-0054), the pods'
  1450.
