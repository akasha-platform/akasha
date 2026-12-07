# Open questions and pending verifications

Everything here is **not decided or not proven yet**. Each item names the phase where it must
be resolved. When resolved, move the answer into the relevant ADR (or a new one) and delete the
item here.

## A. Tests that must pass before relying on a design choice

| # | Test | Why | Phase |
|---|---|---|---|
| A4 | barman-cloud (CloudNativePG) and K3s `etcd-s3` uploads to versitygw | Inferred compatibility | P4–P5 |
| A6 | cert-manager Vault issuer against OpenBao | Not documented by cert-manager | P5 |
| A7 | OpenTofu `openbao` key provider against OpenBao 2.7 (Transit keys for the L2 and L3 states, ADR-0032) | Documented against Vault 1.14 | P3 |
| A8 | External Secrets Operator Vault provider against OpenBao (JWT auth) | Tested upstream only with old versions | P5 |
| A9 | Free page reporting end to end (K3s VM → compute → host) | Inferred only | P1/P4 |
| A10 | KSM A/B: profit, ksmd CPU, Galera/RabbitMQ/etcd latency with KSM on vs off | No published nested benchmark | P7 |
| A11 | Live migration of a K3s VM between computes; evacuation; expected "No valid host" for hard anti-affinity | Failure drills | P7 |
| A12 | Restore drills: etcd snapshot, CloudNativePG PITR, OpenBao raft snapshot, restic from AWS | A backup is only real once restored | P7 |
| A25 | Bastion memory during a sandboxed `tofu` run with the OpenStack provider (ADR-0032); the rest of A2 is answered (ADR-0055: 225 MiB at its lowest during `kolla-ansible deploy`) | The 768 MiB bastion (ADR-0030) is ESTIMATED for that run | P3 |

## B. Decisions deliberately deferred

| # | Decision | Options | Phase |
|---|---|---|---|
| B1 | RAM cut-downs for the K3s guests: Nova may place 5 239 MiB on each compute (ADR-0055: `reserved_host_memory_mb` 2304), below the planned 5.5–6 GiB per compute (server 2.5 + worker 3–3.5, or CI node + worker). The 1 GiB freed by `insa`'s smaller margin went to `os-ctl01` (ADR-0061), not to the K3s guests | smaller flavours · shorter metrics/log retention · one PostgreSQL instance for prod · merge CI node into workers · defer/drop Octavia (NodePort) · replace Kyverno with native ValidatingAdmissionPolicy (~0.45 GB, loses image-signature checks) | P4 |
| B6 | Add `net01` (dedicated network node) | only if ≥ 1.5 GB spare after A2 | P7 |
| B8 | Root disks of K3s VMs; metadata delivery | Cinder boot-from-volume (no disk copy on live migration, uses the 120 G Cinder LV) · local ephemeral on the computes · config drive (blocks block migration) vs metadata service | P3/P4 |
| B12 | SSH authentication of the CI runner to the bastion wrapper (ADR-0032): the OpenBao SSH CA is out of the runner's reach and Tailscale SSH would bypass `ForceCommand`; a static low-value key as a GitHub secret is the remaining option, a long-lived secret | static key · other | P3 |
| B13 | Offline backup of the OpenBao Transit keys that encrypt the L2/L3 states: exportable keys with plaintext backup (cannot be turned off later) or rely on the off-site OpenBao raft snapshots plus the unseal shares | exportable key backup · raft snapshots only | P3 |
| B14 | Off-AWS copy of the L2/L3 states, like ADR-0031's for L0, or none (they can be rebuilt by import) | copy after apply · none | P3 |
| B15 | Tailnet policy: the CI tag may reach only the bastion's SSH port (change to the owner's tailnet policy, ADR-0008 step 4c) | yes · other | P3 |
| B17 | Own Kolla images: Kolla's `quay.io/openstack.kolla` images are "meant only for testing" (ADR-0054 Updates). `kolla-build` from the pinned commit in CI, pushed to a registry of akasha's (GHCR?), signed (cosign) and with an SBOM; then `docker_registry` and `docker_namespace` change | build in CI · keep the test images | P4–P5 |
| B18 | Host firewall of the OpenStack nodes (`os-ctl01`, `os-cmp01`, `os-cmp02`): Kolla sets none and Docker adds no rule (ADR-0054), so every service listens to the whole management network and the tailnet. Which ports, from which ranges, without breaking Kolla's own traffic (Galera, RabbitMQ, OVN, iSCSI, VNC, live migration) | nftables role like `vm_firewall` · rely on the router and the lab's ranges | after P2, before P3 |
| B19 | Cinder's thin provisioning: the LVM back end runs a thin pool `cinder-volumes-pool` (114 GiB) and lets volumes add up to 20 times it (`max_over_subscription_ratio` 20.0, ADR-0054 Implementation). A full pool fails every volume's writes at once | thick (`lvm_type = default`) · thin with a lower ratio, quotas and an alert on the pool's fill | P3 |
| B20 | A second site outside `insa`'s failure domain: the owner's spare laptop at home (4 threads, 3.7 GiB, 120 GB SSD, Debian 12 kept on LTS, Wi-Fi only, no battery seen), already on the tailnet. ADR-0015 asks for "a second scraper or a dead-man's-switch alert" outside that domain. Order chosen by the owner on 2026-11-29: (0) prepare it: lid switch ignored, BIOS "Power On with AC Attach", its Docker containers removed, a `tag:` with grants to named IP:ports only and policy tests, Ansible, an ADR; (1) an external watcher; (2) the monitoring centre at home, only if RAM runs short; (3) a third backup copy. Kolla can run its exporters without its Prometheus server (`enable_prometheus_server`, VERIFIED); a Prometheus core developer advises scraping only targets that share its failure domain ([Robust Perception](https://www.robustperception.io/dont-cross-the-screams-monitoring-across-failure-domains)) | (1) watcher, such as Gatus (about 20–100 MB): `insa` over Tailscale, the API VIP and its certificate's expiry, OpenBao `sys/health` (503 when sealed), the Watchdog of Kolla's Prometheus, its own heartbeat to healthchecks.io, notifications by ntfy or Telegram (answers C3) · (2) Prometheus server and Grafana at home, exporters only in the lab: about 0.3–0.5 GB less on `os-ctl01` (ESTIMATED), later a K8s agent with `remote_write` (B1); data and alerts depend on the link · (3) restic copy to a `rest-server --append-only` | P2 step 7d (owner, 2026-11-30, `os-ctl01` short of RAM after Octavia, ADR-0057 Updates): (0) ✅ 2026-12-03 (ADR-0058), (2) with Alertmanager ✅ 2026-12-04 (ADR-0059; about 105 MiB came back on `os-ctl01`), (1) ✅ 2026-12-04 (ADR-0060: healthchecks.io as dead man's switch, the blackbox exporter at home, alerts to Discord); P4: (2) for K3s; after P2: (3) |
| B21 | Gaps in the lab's metrics when the home node's link drops. On the first night (2026-12-03) the home node lost the Internet twice, for about 80 and 15 minutes (ADR-0059 Implementation): every lab target was down, `LabUnreachable` fired, and those minutes are missing. Both ends report UDP blocked, so the traffic always goes through a DERP relay | keep the gaps (accepted by ADR-0059) · a Prometheus agent next to the lab that keeps the samples while the link is down and sends them with `remote_write` once it is back (on `insa`: a guest service there, ADR-0027; or on a lab VM: memory) · the K8s agent of P4 (B20 (2)) | owner, after more days of data; before P4 |
| B22 | Is OpenBao sealed? Nothing watches it since ADR-0060 Updates: port 8200 on `core` admits the bastion only (ADR-0047), so neither the home node (seen as `10.255.255.1`) nor Kolla's blackbox exporter on `os-ctl01` can read `sys/health`. A seal shows only when the bastion, Kolla or OpenTofu needs OpenBao, or when `infra/scripts/lab-health.sh` runs (on demand, step 8e) | an exporter on `core` itself, scraped by the home node (a new port on `core` for one read-only source) · a check run by the bastion, pushed to the dead man's switch · a source exception for `os-ctl01` (ADR-0047 Updates) · keep it unwatched | owner, before P3 (OpenTofu relies on OpenBao) |

## C. Questions never discussed yet

| # | Question | Phase |
|---|---|---|
| C1 | Should the NovaShop demo be reachable from the Internet (e.g. a tunnel) for the portfolio, or only through Tailscale? | P6 |
| C2 | Is there a real domain name (for public TLS / DNS-01), or only `akasha.internal`? | P5 |
| C3 | Retention targets for metrics and logs? (Where alerts go: answered by ADR-0060, a Discord channel.) | P5/P7 |
| C4 | Report Kolla-Ansible's sysctl default upstream? `kolla_sysctl_conf_path` defaults to `/etc/sysctl.conf`, which Debian 13 no longer reads at boot (ADR-0063). An outward post under the owner's account: Claude may draft it, the owner decides and sends | any |
| C5 | Which user for Horizon day to day? Today only `admin` logs in (step 8d); P3 creates projects and users with OpenTofu | P3 |

## D. Facts to re-check right before use

Versions and prices move fast; the research notes date from 2026-11-08. Re-check at least:
kolla-ansible 22.x, K3s channel, cloud-provider-openstack chart, ARC, Argo CD, OpenBao,
`dmacvicar/libvirt`, OpenStack provider, Loki chart changes, AWS S3 pricing.
