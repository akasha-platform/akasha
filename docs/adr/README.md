# Architecture Decision Records

Format: [MADR 4.0](https://github.com/adr/madr). One decision per file. After acceptance the
decision itself is never rewritten: a change of decision is a new ADR, and the old one gets
its status changed or a dated note pointing to the new one. Only dated sections may be added:
`Implementation (<date>)`, `Confirmation`, and an `Updates` list (owner's rule of 2026-11-18).

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions with MADR | accepted |
| [0002](0002-github-organization-and-two-repositories.md) | GitHub organization and two repositories | accepted |
| [0003](0003-keep-openstack-as-private-cloud.md) | Keep OpenStack as the private-cloud layer | accepted |
| [0004](0004-kolla-ansible-2026-1.md) | Replace DevStack with Kolla-Ansible 2026.1 on Debian 13 | accepted |
| [0005](0005-run-vms-directly-on-libvirt.md) | Remove the Proxmox layer; run VMs directly on libvirt | accepted |
| [0006](0006-openstack-topology-v1b.md) | OpenStack topology: 1 controller + 2 computes, 3 OVN gateway chassis | accepted |
| [0007](0007-opentofu-and-providers.md) | OpenTofu with pinned libvirt and OpenStack providers | accepted |
| [0008](0008-host-networking-and-access.md) | Host networking, NAT boundary and Tailscale-only access | accepted |
| [0009](0009-host-disk-layout.md) | Host disk layout on LVM | accepted |
| [0010](0010-kubernetes-on-openstack.md) | Kubernetes: K3s on Nova with OpenStack integrations | accepted |
| [0011](0011-openbao-secrets-and-pki.md) | OpenBao for secrets, PKI and workload identity | accepted |
| [0012](0012-object-storage-and-backups.md) | Object storage and backups | accepted |
| [0013](0013-ci-cd-security-model.md) | CI/CD security model for a public repository | accepted |
| [0014](0014-gitops-with-argo-cd.md) | GitOps with Argo CD and a separate gitops repository | accepted |
| [0015](0015-observability-stack.md) | Observability stack | accepted |
| [0016](0016-host-memory-headroom.md) | Host memory headroom techniques | proposed |
| [0017](0017-ingress-traefik-gateway-api.md) | Ingress: Traefik with Gateway API behind an Octavia L4 load balancer | accepted |
| [0018](0018-postgresql-cloudnativepg.md) | PostgreSQL with CloudNativePG | accepted |
| [0019](0019-certificate-management.md) | Certificate management: OpenBao PKI, cert-manager, trust-manager | accepted |
| [0020](0020-policy-engine-kyverno.md) | Policy engine: Kyverno with Pod Security Admission | accepted |
| [0021](0021-repository-layout.md) | Repository layout | accepted |
| [0022](0022-pinned-toolchain.md) | Pinned and verified developer toolchain (mise + uv) | accepted |
| [0023](0023-local-hooks-and-lint-ci.md) | Local git hooks and lint CI share one check list | accepted |
| [0024](0024-dependency-updates-and-allowed-actions.md) | Dependency updates with Renovate and an allow-list of GitHub Actions | accepted |
| [0025](0025-signed-commits-and-rulesets.md) | Signed commits and repository rulesets protecting `main` | accepted |
| [0026](0026-ansible-conventions.md) | Ansible conventions for host configuration | accepted |
| [0027](0027-guest-on-the-school-host.md) | akasha is a guest on the school host: minimal footprint and reviewed host changes | accepted |
| [0028](0028-lab-edge-router-debian.md) | Lab edge router: a minimal Debian 13 VM instead of OPNsense | accepted |
| [0029](0029-lab-time-source.md) | Lab time source: the edge router keeps UTC over HTTPS and serves NTP to the lab | accepted (router part replaced by 0036) |
| [0030](0030-ram-budget.md) | RAM budget: at least 3 GiB of the host stays free, by plan | accepted |
| [0031](0031-l0-state-in-aws-s3.md) | L0 OpenTofu state in a dedicated AWS S3 bucket | accepted |
| [0032](0032-ci-states-in-aws-s3.md) | CI-applied OpenTofu states in AWS S3, applied from the bastion | accepted |
| [0033](0033-lab-vm-conventions.md) | Conventions for the lab's VMs on `insa` | accepted |
| [0034](0034-vga-adapter-on-lab-vms.md) | A VGA adapter on every lab VM, still without a display | accepted |
| [0035](0035-access-to-the-lab-vms.md) | Access to the lab's VMs: SSH keys, a console password and passwordless sudo | accepted |
| [0036](0036-router-time-over-ntp.md) | The edge router follows UTC over NTP with chrony and serves it to the lab | accepted |
| [0037](0037-router-firewall-and-forwarding.md) | Firewall and forwarding of the edge router | accepted |
| [0038](0038-data-disks-outlive-vms.md) | Data disks of the lab's VMs outlive the VMs | accepted |
| [0039](0039-openbao-on-core-bootstrap.md) | OpenBao on core: pinned package, localhost until its initialisation, and a host firewall | accepted |
| [0040](0040-bastion-toolchain.md) | Toolchain of the bastion: pinned mise, the repository at one commit, an unprivileged user | accepted |
| [0041](0041-openstack-node-vms.md) | OpenStack node VMs: dedicated sibling P-cores, three NICs, a raw LV for Cinder | accepted |
| [0042](0042-updates-of-pinned-release-binaries.md) | Updates of the release binaries pinned in Ansible roles | accepted |
| [0043](0043-oom-order-of-the-lab-vms.md) | OOM order of the lab VMs on the school's host | accepted |
| [0044](0044-offline-root-ca.md) | The lab's offline root CA | accepted |
| [0045](0045-openbao-initialisation-and-administration.md) | OpenBao: initialisation, unseal shares, audit log and administrator | accepted |
| [0046](0046-openbao-pki-intermediate.md) | OpenBao's intermediate CA, configured with OpenTofu | accepted |
| [0047](0047-openbao-tls-and-network-access.md) | OpenBao's TLS listener, its certificate and who may reach it | accepted |
| [0048](0048-off-site-backups-restic-s3-object-lock.md) | Off-site backups: restic to AWS S3 with Object Lock in compliance mode | accepted |
| [0049](0049-openbao-daily-backup.md) | OpenBao's daily off-site backup from core | accepted |
| [0050](0050-bastion-ssh-certificates-from-openbao.md) | SSH from the bastion to the OpenStack nodes with short-lived certificates from OpenBao | accepted |
| [0051](0051-kolla-toolchain.md) | Kolla-Ansible's toolchain: a stable/2026.1 commit, the repository's Python, its own collections | accepted |
| [0052](0052-kolla-passwords-in-openbao.md) | Kolla's passwords in OpenBao KV v2, on the bastion only in RAM during a run | accepted |
| [0053](0053-openstack-api-tls-and-vips.md) | TLS of the OpenStack APIs from OpenBao's PKI, on two VIPs | accepted |
| [0054](0054-first-openstack-deployment.md) | The first OpenStack deployment: services, memory tuning, tenant MTU, software sources | accepted |
| [0055](0055-measured-memory-of-the-openstack-nodes.md) | Measured memory of the OpenStack nodes: Nova's reserved memory, the metadata agent, Horizon | accepted |
| [0056](0056-kolla-prometheus-in-the-lab.md) | Kolla's Prometheus in the lab: Alertmanager inside only, 7 days, a slower OpenStack exporter | accepted |
| [0057](0057-octavia-with-the-ovn-provider.md) | Octavia with the OVN provider only, Kolla's five containers, checked with a real load balancer | accepted |
| [0058](0058-home-node-base.md) | The home node: a tagged tailnet server, managed by Ansible, hardened before it watches the lab | accepted |
| [0059](0059-monitoring-at-home.md) | Prometheus' server and Alertmanager on the home node, from pinned upstream releases | accepted |
| [0060](0060-alerts-by-email-and-external-watch.md) | Alerts by email, probes from the home node, and an external dead man's switch | accepted |
| [0061](0061-controller-memory-and-horizon.md) | More memory for the controller: `insa` keeps 2 GiB free, `os-ctl01` gets 9 GiB, Horizon on | accepted |
| [0062](0062-daily-mariadb-backup-off-site.md) | Daily MariaDB backup on the controller, copied off-site with restic | accepted |
| [0063](0063-kolla-sysctls-in-sysctl-d.md) | Kolla's host sysctls go to `/etc/sysctl.d/99-kolla.conf` | accepted |
| [0064](0064-openbao-seal-heartbeat.md) | `core` sends a heartbeat of OpenBao's seal state to healthchecks.io | accepted |
| [0065](0065-openstack-node-firewall.md) | Host firewall of the OpenStack nodes: the cluster trusts itself, the rest is filtered | accepted |
| [0066](0066-l2-openstack-resources.md) | L2: the OpenStack resources the Kubernetes cluster runs in | accepted |
| [0067](0067-l2-state-bucket-encryption-and-credentials.md) | The L2 and L3 states: bucket, Transit encryption, and the credentials of the hand-applied L2 | accepted |
| [0068](0068-ci-pull-based-tofu-agent.md) | CI runs OpenTofu through a pull-based agent on a runner VM | accepted |
| [0069](0069-runner-memory-and-insa-minimum.md) | insa's memory minimum becomes 1.5 GiB for a 512 MiB runner, with an alert on insa's memory | accepted |
| [0070](0070-runner-identities-approle-and-roles-anywhere.md) | The runner's identities: an OpenBao AppRole with token roles, and IAM Roles Anywhere | accepted |
| [0071](0071-ci-agent-pull-request-plans.md) | The CI agent's pull-request plans: a standard-library Python service with sandboxed jobs | accepted |
| [0072](0072-ci-agent-main-plans-applies-and-drift.md) | The CI agent on `main`: plans after a merge, `/apply`, the nightly drift plan and the ruleset | accepted |
| [0073](0073-anti-spoofing-on-br-mgmt.md) | Anti-spoofing on `br-mgmt`: libvirt network filters on the router, the bastion, `core` and the runner | accepted |
| [0074](0074-k3s-vms-disks-access-and-first-apply.md) | The K3s VMs: root disks on the computes, the API through the tailnet, the first applies by hand | accepted |
| [0075](0075-k3s-installation-and-hardening.md) | Installing K3s: the official collection with a pinned K3s, and a first level of hardening | accepted |
| [0076](0076-k3s-link-to-openstack.md) | The K3s cluster's link to OpenStack: how it is installed, its credential, its firewall | accepted |
| [0077](0077-k3s-etcd-backup.md) | The K3s cluster's etcd goes off-site with restic | accepted |
| [0078](0078-computes-without-kvm-async-page-faults.md) | The computes boot without KVM's async page faults | accepted |
| [0079](0079-k3s-vms-in-the-home-monitoring.md) | The K3s VMs in the home node's monitoring: a node exporter each, a floating IP per worker | accepted |
| [0080](0080-k3s-vms-clock-after-a-freeze.md) | The K3s VMs' clock: chrony, the router as only source, a step at any update | accepted |
