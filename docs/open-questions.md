# Open questions and pending verifications

Everything here is **not decided or not proven yet**. Each item names the phase where it must
be resolved. When resolved, move the answer into the relevant ADR (or a new one) and delete the
item here.

## A. Tests that must pass before relying on a design choice

| # | Test | Why | Phase |
|---|---|---|---|
| A4 | barman-cloud (CloudNativePG) and K3s `etcd-s3` uploads to versitygw | Inferred compatibility | P4–P5 |
| A6 | cert-manager Vault issuer against OpenBao | Not documented by cert-manager | P5 |
| A8 | External Secrets Operator Vault provider against OpenBao (JWT auth) | Tested upstream only with old versions | P5 |
| A9 | Free page reporting end to end (K3s VM → compute → host) | Inferred only | P1/P4 |
| A10 | KSM A/B: profit, ksmd CPU, Galera/RabbitMQ/etcd latency with KSM on vs off | No published nested benchmark | P7 |
| A11 | Live migration of a K3s VM between computes; evacuation; expected "No valid host" for hard anti-affinity | Failure drills | P7 |
| A12 | Restore drills: etcd snapshot, CloudNativePG PITR, OpenBao raft snapshot, restic from AWS | A backup is only real once restored | P7 |
| A25 | Memory of the runner VM (512 MiB, ADR-0069) during a sandboxed `tofu` apply with the OpenStack provider, and insa's memory gate before creating it (minimum 1.5 GiB) | A plan of L2 measured (ADR-0071, 2026-12-10): a job's peak 66–146 MiB under `MemoryMax=300M`, the agent 35 MiB, the runner 107 MiB of its 464 at rest. The first apply by the agent (2026-12-12, one resource forgotten, no API call to change anything) peaked at 55.9 MiB, the plan after it at 64.7 MiB: a lower bound. Applies that changed resources through the API (2026-12-12 and 14, two and one in place): 56.9 and 57.9 MiB; the plans of `main` 64–65 MiB, but 138.3 MiB for the first job after a night idle (INFERRED: the binaries read again into the page cache, which the unit's peak counts). An apply that creates resources not yet | P3 |

## B. Decisions deliberately deferred

| # | Decision | Options | Phase |
|---|---|---|---|
| B1 | RAM cut-downs for the K3s guests: Nova may place 5 239 MiB on each compute (ADR-0055: `reserved_host_memory_mb` 2304), below the planned 5.5–6 GiB per compute (server 2.5 + worker 3–3.5, or CI node + worker). The 1 GiB freed by `insa`'s smaller margin went to `os-ctl01` (ADR-0061), not to the K3s guests | smaller flavours · shorter metrics/log retention · one PostgreSQL instance for prod · merge CI node into workers · defer/drop Octavia (NodePort) · replace Kyverno with native ValidatingAdmissionPolicy (~0.45 GB, loses image-signature checks) | P4 |
| B6 | Add `net01` (dedicated network node) | only if ≥ 1.5 GB spare after A2 | P7 |
| B8 | Root disks of K3s VMs; metadata delivery | Cinder boot-from-volume (no disk copy on live migration, uses the 120 G Cinder LV) · local ephemeral on the computes · config drive (blocks block migration) vs metadata service | P3/P4 |
| B17 | Own Kolla images: Kolla's `quay.io/openstack.kolla` images are "meant only for testing" (ADR-0054 Updates). `kolla-build` from the pinned commit in CI, pushed to a registry of akasha's (GHCR?), signed (cosign) and with an SBOM; then `docker_registry` and `docker_namespace` change | build in CI · keep the test images | P4–P5 |
| B20 | A second site outside `insa`'s failure domain: the owner's spare laptop at home (4 threads, 3.7 GiB, 120 GB SSD, Debian 12 kept on LTS, Wi-Fi only, no battery seen), already on the tailnet. ADR-0015 asks for "a second scraper or a dead-man's-switch alert" outside that domain. Order chosen by the owner on 2026-11-29: (0) prepare it: lid switch ignored, BIOS "Power On with AC Attach", its Docker containers removed, a `tag:` with grants to named IP:ports only and policy tests, Ansible, an ADR; (1) an external watcher; (2) the monitoring centre at home, only if RAM runs short; (3) a third backup copy. Kolla can run its exporters without its Prometheus server (`enable_prometheus_server`, VERIFIED); a Prometheus core developer advises scraping only targets that share its failure domain ([Robust Perception](https://www.robustperception.io/dont-cross-the-screams-monitoring-across-failure-domains)) | (1) watcher, such as Gatus (about 20–100 MB): `insa` over Tailscale, the API VIP and its certificate's expiry, OpenBao `sys/health` (503 when sealed), the Watchdog of Kolla's Prometheus, its own heartbeat to healthchecks.io, notifications by ntfy or Telegram (answers C3) · (2) Prometheus server and Grafana at home, exporters only in the lab: about 0.3–0.5 GB less on `os-ctl01` (ESTIMATED), later a K8s agent with `remote_write` (B1); data and alerts depend on the link · (3) restic copy to a `rest-server --append-only` | P2 step 7d (owner, 2026-11-30, `os-ctl01` short of RAM after Octavia, ADR-0057 Updates): (0) ✅ 2026-12-03 (ADR-0058), (2) with Alertmanager ✅ 2026-12-04 (ADR-0059; about 105 MiB came back on `os-ctl01`), (1) ✅ 2026-12-04 (ADR-0060: healthchecks.io as dead man's switch, the blackbox exporter at home, alerts to Discord); P4: (2) for K3s; after P2: (3) |
| B21 | Gaps in the lab's metrics when the home node's link drops. On the first night (2026-12-03) the home node lost the Internet twice, for about 80 and 15 minutes (ADR-0059 Implementation): every lab target was down, `LabUnreachable` fired, and those minutes are missing. Both ends report UDP blocked, so the traffic always goes through a DERP relay | keep the gaps (accepted by ADR-0059) · a Prometheus agent next to the lab that keeps the samples while the link is down and sends them with `remote_write` once it is back (on `insa`: a guest service there, ADR-0027; or on a lab VM: memory) · the K8s agent of P4 (B20 (2)) | owner, after more days of data; before P4 |
| B23 | Address spoofing on `br-mgmt`: the nodes' firewall trusts source addresses (ADR-0065), and so do OpenBao's bindings of the runner's AppRole and tokens to `10.10.0.13` (ADR-0070), so root on the router, the bastion or `core` can forge a node's address (ARP on the shared layer 2), and a compromised router can forge `10.255.255.1` | permanent neighbour entries for one another on the three nodes (forged TCP gets no answer) · libvirt `nwfilter` `clean-traffic` on the NICs of the router, the bastion and `core` (domains on `insa`, restarts; may drop what the router routes) · keep it documented | owner, before P4 |
| B24 | Octavia's member status after a live migration. In B18's smoke test (2026-12-07, ADR-0065 Updates), after an instance moved to the other compute and the other member was stopped, Octavia showed the running member `ERROR` and the stopped one `ONLINE`, while OVN's `Service_Monitor` (online/offline) and the traffic were right; `octavia_driver_agent` logged no error | reproduce, then report to `ovn-octavia-provider` · resync (restart the driver agent) after migrations · accept it | P4 (the K3s cloud provider reads Octavia's status) |
| B25 | Alerting on OpenBao's audit log: a login of the AppRole `runner` from another address, a denied request, logins at odd rates (ADR-0070) | a script on `core` reading the audit log into healthchecks.io · ship the log to the home node's monitoring · read it by hand after each incident | P3–P5 |
| B26 | The CI agent's credentials outlive its jobs (independent review of step 3d-6b, 2026-12-10): the OpenBao child token of a job (`tofu-pr` 15 minutes, an apply's `tofu-main` one hour, narrowed to `tofu-l2-state`) and its AWS session (`runner-pr` read-only, `runner-main` read-write) are not revoked when the job ends, and `relogin()` leaves the agent's previous token alive until its expiry; all are in the agent's memory or the runner's tmpfs only. The Keystone token is revoked | revoke by accessor after each job (`auth/token/revoke-accessor` in the policy `runner-agent`, an apply of the stack `openbao`) and revoke the old agent token on relogin · keep the expiry as the bound | owner, after 3d-6 |

## C. Questions never discussed yet

| # | Question | Phase |
|---|---|---|
| C1 | Should the NovaShop demo be reachable from the Internet (e.g. a tunnel) for the portfolio, or only through Tailscale? | P6 |
| C2 | Is there a real domain name (for public TLS / DNS-01), or only `akasha.internal`? | P5 |
| C3 | Retention targets for metrics and logs? (Where alerts go: answered by ADR-0060, a Discord channel.) | P5/P7 |
| C4 | Report Kolla-Ansible's sysctl default upstream? `kolla_sysctl_conf_path` defaults to `/etc/sysctl.conf`, which Debian 13 no longer reads at boot (ADR-0063). An outward post under the owner's account: Claude may draft it, the owner decides and sends | any |

## D. Facts to re-check right before use

Versions and prices move fast; the research notes date from 2026-11-08. Re-check at least:
kolla-ansible 22.x, K3s channel, cloud-provider-openstack chart, ARC, Argo CD, OpenBao,
`dmacvicar/libvirt`, OpenStack provider, Loki chart changes, AWS S3 pricing.
