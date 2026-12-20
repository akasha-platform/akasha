# Architecture overview

Status: target design, decided 2026-11-08 (see [ADRs](../adr/README.md)).
Numbers marked *est.* are estimates to be replaced by measurements.

## 0. Goals and priorities

- **Why:** learn and demonstrate how professional teams build and operate a private cloud and a
  Kubernetes platform, as a portfolio project. The original TD2/TD3 subjects are only the
  starting point; they no longer constrain the scope (there is no TD3 subject to follow).
- **OpenStack replaces a paid public cloud** (AWS/GCP) as the IaaS layer.
- **Priorities (equal, not ranked):** security · CI/CD running *inside* the Kubernetes clusters
  ("construire le flux CI/CD … au sein de nos clusters Kubernetes") · monitoring and operations.
- **Method:** production practices first; where the lab cannot reproduce a production guarantee,
  say so explicitly (§7) instead of faking it.

## 1. Constraints

- **One physical host** (school-provided, owner has full administrative rights): Intel i7-14700
  (8 P-cores with HT + 12 E-cores = 28 threads), 31 GiB usable RAM, 954 GiB NVMe (477 GiB
  unallocated), Debian 13. No extra hardware is possible. Two other libvirt VMs on the host
  are always powered off and are not part of the budget.
- The host also has a campus network uplink; lab traffic must never enter the campus LAN.
- Remote access only through Tailscale.
- The repository is public.

Consequence: every "multi-node" property below is simulated on one failure domain.
The design reproduces production **mechanisms** (role separation, overlay networks,
anti-affinity, GitOps, PKI, backups) and documents where it cannot reproduce
production **guarantees** (HA control planes, Ceph, N+2 capacity).

## 2. Layers

```
L5 App        NovaShop (frontend, API, PostgreSQL) — namespaces dev / prod
L4 Platform   Argo CD · Traefik + Gateway API · cert-manager · External Secrets · Kyverno
              CloudNativePG · kube-prometheus-stack · Loki · Alloy · ARC runners
L3 K8s        K3s: 1 server + 2 workers, on Nova VMs (a CI node is decided in P5)
L2 Resources  OpenStack projects, users, app credentials, networks, images, flavors (OpenTofu)
L1 OpenStack  Kolla-Ansible 2026.1 · 1 controller + 2 computes · ML2/OVN · Octavia (OVN provider)
L0 Host       libvirt/KVM VMs (OpenTofu) · Linux bridges · nftables · edge router · bastion · core
```

## 3. L0 — host and VMs

All VMs are libvirt guests created by OpenTofu (`dmacvicar/libvirt` 0.9.9). There is no
Proxmox layer, so Kubernetes VMs run at nesting level 2 ([ADR-0005](../adr/0005-run-vms-directly-on-libvirt.md)).

| VM | Role | vCPU (pinned) | RAM | Disk |
|---|---|---|---|---|
| router | Edge router/firewall (nftables, no NAT), DNS (Unbound), NTP (chrony, UTC over NTP); Debian 13 ([ADR-0028](../adr/0028-lab-edge-router-debian.md), [ADR-0029](../adr/0029-lab-time-source.md), [ADR-0036](../adr/0036-router-time-over-ntp.md)) | 1 → E-core | 0.5 GB | 8 G |
| bastion | Runs OpenTofu/Ansible/Kolla from the laptop's sessions | 1 → E-cores | 0.75 GiB (768 MiB) + 1 GiB guest swap | 20 G |
| core | OpenBao (secrets, PKI, SSH CA, JWT auth) + versitygw (in-lab S3) | 1 → E-cores | 0.6 GiB (614 MiB) | 20 G + 30 G data |
| runner | CI agent: polls GitHub, runs `tofu` for L2/L3 in a sandbox ([ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md), [ADR-0069](../adr/0069-runner-memory-and-insa-minimum.md)); the agent runs since P3 step 3d-5 ([ADR-0071](../adr/0071-ci-agent-pull-request-plans.md), [ADR-0072](../adr/0072-ci-agent-main-plans-applies-and-drift.md)) | 1 → E-cores | 0.5 GiB (512 MiB) + 512 MiB guest swap | 20 G |
| os-ctl01 | OpenStack control plane, API VIP (HAProxy/keepalived), Cinder LVM, OVN gateway | 4 → P-cores | 8 GiB; 9 GiB from P2 step 8 ([ADR-0061](../adr/0061-controller-memory-and-horizon.md)) | 60 G + 120 G raw LV |
| os-cmp01 | Nova compute + OVN gateway chassis (AZ a) | 6 → P-cores | 7.6 GiB (7 782 MiB) | 100 G |
| os-cmp02 | Nova compute + OVN gateway chassis (AZ b) | 6 → P-cores | 7.6 GiB (7 782 MiB) | 100 G |
| host | Debian (school desktop), libvirt, QEMU overhead of 7 VMs, Tailscale | E-cores | 3 GiB planned (1.73 measured idle) | — |

**RAM budget** ([ADR-0030](../adr/0030-ram-budget.md)): VMs 25.05 GiB + host's own use
3 GiB (planned) leave 3.04 GiB of the host's 31.09 GiB free, the owner's minimum being
3 GiB; all VMs are headless, and a measurement gate in step 6 confirms it. From P2 step 8 the
minimum is 2 GiB and `os-ctl01` gets the difference (VMs 26.05 GiB, 2.04 GiB free by plan,
[ADR-0061](../adr/0061-controller-memory-and-horizon.md)). From P3 step 3d the minimum is
1.5 GiB, for the 512 MiB runner, with an alert on the host's memory; about 2 GiB stay free in
the worst case measured ([ADR-0069](../adr/0069-runner-memory-and-insa-minimum.md)). Headroom
techniques (KSM, free page reporting, zswap) are a safety buffer, not capacity ([ADR-0016](../adr/0016-host-memory-headroom.md)).

### Networks (Linux bridges on the host)

| Bridge | CIDR | MTU | Purpose |
|---|---|---|---|
| br-transit | 10.255.255.0/29 | 1500 | Host ↔ edge router WAN. The host is the only NAT to the uplink and drops lab → campus LAN |
| br-mgmt | 10.10.0.0/24 | 1500 | Management + OpenStack APIs: router .1, bastion .10, ctl .11, core .12, runner .13, computes .21/.22, internal VIP .100 `api-int`, external VIP .101 `api` (TLS, [ADR-0053](../adr/0053-openstack-api-tls-and-vips.md)) |
| br-tun | 10.30.0.0/24 | 9000 | Geneve overlay between controller and computes |
| br-ext | 10.20.0.0/24 | 1500 | Provider/floating-IP network (FIP pool .100–.250), unaddressed NICs on ctl + computes |

DNS zone: `akasha.internal`. Access from the operator laptop: Tailscale subnet router on the host.

### Disk

```
NVMe free space (477 GiB) → LVM VG vg_akasha
├─ lv_images 320 GiB  XFS → libvirt dir pool "akasha" (thin qcow2; ≈346 GB allocated, over-allocation monitored)
├─ lv_cinder 120 GiB  raw → attached to os-ctl01 → guest VG "cinder-volumes"
└─ ~37 GiB free for LVM snapshots / growth
```

## 4. L1 — OpenStack

Kolla-Ansible 2026.1 "Gazpacho" (SLURP), Debian 13 hosts, ML2/OVN with distributed
floating IPs, three OVN gateway chassis (controller + both computes), Cinder LVM,
Octavia with the OVN provider (L4 only), Secure RBAC defaults. Low-RAM tuning:
one worker per API, no Heat, no fluentd, no `cinder_backup`, Galera buffer pool 512 MB,
RabbitMQ absolute memory watermark, `reserved_host_memory_mb` set from measurements
(expected ~1.8–2.6 GB per compute). Kolla's Prometheus is enabled explicitly (off by default).
**Risk:** 8 GB is tight for the controller (measured references range from ~10 to ~12.3 GB for
comparable setups); real usage is measured right after deployment. Tenant networks get MTU
1500 over the jumbo underlay `br-tun` ([ADR-0054](../adr/0054-first-openstack-deployment.md)).
Passwords and TLS material come from OpenBao. Details: [ADR-0004](../adr/0004-kolla-ansible-2026-1.md),
[ADR-0006](../adr/0006-openstack-topology-v1b.md), [research note](../research/03-kolla-2026.1-findings.md).

## 5. L3/L4 — Kubernetes and platform

| VM (Nova) | Role | RAM *est.* | Anti-affinity group |
|---|---|---|---|
| k3s-server-1 | K3s server, embedded etcd, snapshots off-site | 2.5 GB | B |
| k3s-worker-1/2 | Workloads | 3–3.5 GB each | A |
| k3s-ci-1 | Tainted node for ARC runners and BuildKit; only if P5 chooses it (open question B28) | 2–2.5 GB | B |

Total guest RAM available ≈ 10–12 GB *est.*; platform working set ≈ 10.3 GB steady,
≈ 12.3 GB during image builds *est.* (the app itself is only ~0.5 GB; most of it is OS + K3s
and platform services). Cut-downs, if needed, are chosen after measurement from the list in
[open-questions.md](../open-questions.md).

## 6. Delivery and trust

- Infra changes: an agent on the runner VM polls GitHub (outbound only) and reports through a
  GitHub App; pull requests get a plan without cloud credentials, `main` is applied on the
  owner's `/apply` comment ([ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md)).
- App changes: build on ARC (push/tag only), sign with cosign, attest, push to GHCR,
  open a PR in `akasha-gitops`; Argo CD syncs.
- Secrets: OpenBao (Shamir unseal by hand after each host reboot). Root CA offline.
- Access: the bastion reaches the OpenStack nodes with 8-hour SSH certificates signed by
  OpenBao's SSH CA ([ADR-0050](../adr/0050-bastion-ssh-certificates-from-openbao.md)).
- OpenTofu states: L0 (all VMs on the host, applied by the owner) in one AWS S3 bucket
  (ADR-0031); L2 and L3 (applied by the CI agent on the runner, ADR-0068, replacing the
  bastion of ADR-0032) in a second one (ADR-0032, ADR-0067); all encrypted client-side (L2's
  with OpenBao Transit) and locked with `use_lockfile`.
- Data and backups: restic sends OpenBao's raft snapshots, OpenStack's database and K3s' etcd
  snapshots off-site, to AWS S3 Standard with Object Lock (ADR-0049, ADR-0062, ADR-0077).
  CloudNativePG's backups are decided in P5 (planned: an in-lab S3, versitygw on `core`). VM
  disks are rebuilt from code.

## 7. Production north star (not built here)

What a real deployment of the same platform would use, and why the lab differs:

| Production | Lab | Reason |
|---|---|---|
| 3+ controllers (Galera/RabbitMQ/OVN quorum) | 1 controller | RAM; quorum on one host would be cosmetic |
| Dedicated network nodes / BGP | Gateways on ctl + computes; `net01` optional later | RAM |
| Ceph (≥3–5 nodes) | Cinder LVM on one node | RAM, single disk |
| N+1/N+2 compute capacity | 2 computes, CI node as preemptible spare | RAM |
| 3 K8s control-plane nodes in 3 zones | 1 K3s server + etcd snapshots | Only 2 hypervisors |
| Dedicated monitoring nodes | Kolla Prometheus on the controller, platform monitoring in K3s | RAM (a dedicated node would cost 1.5–2 GB) |
| HA Vault/OpenBao with auto-unseal (KMS/HSM) | 1 OpenBao node, Shamir | No KMS/HSM |
