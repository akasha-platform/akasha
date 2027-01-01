# Open questions and pending verifications

Everything here is **not decided or not proven yet**. Each item names the phase where it must
be resolved. When resolved, move the answer into the relevant ADR (or a new one) and delete the
item here.

## A. Tests that must pass before relying on a design choice

| # | Test | Why | Phase |
|---|---|---|---|
| A4 | barman-cloud (CloudNativePG) uploads to versitygw, or to AWS (versitygw is not installed, ADR-0077) | Inferred compatibility | P5 |
| A6 | cert-manager Vault issuer against OpenBao | Not documented by cert-manager | P5 |
| A8 | External Secrets Operator Vault provider against OpenBao (JWT auth) | Tested upstream only with old versions | P5 |
| A9 | Free page reporting end to end (K3s VM → compute → host) | Inferred only | P1/P4 |
| A10 | KSM A/B: profit, ksmd CPU, Galera/RabbitMQ/etcd latency with KSM on vs off | No published nested benchmark | P7 |
| A11 | Live migration of a K3s VM between computes; evacuation; expected "No valid host" for hard anti-affinity | Failure drills | P7 |
| A12 | Restore drills: etcd snapshot, CloudNativePG PITR, OpenBao raft snapshot, restic from AWS | A backup is only real once restored | P7 |

## B. Decisions deliberately deferred

| # | Decision | Options | Phase |
|---|---|---|---|
| B1 | RAM cut-downs for the K3s guests: Nova may place 5 239 MiB on each compute (ADR-0055: `reserved_host_memory_mb` 2304), below the planned 5.5–6 GiB per compute (server 2.5 + worker 3–3.5, or CI node + worker). The 1 GiB freed by `insa`'s smaller margin went to `os-ctl01` (ADR-0061), not to the K3s guests | smaller flavours · shorter metrics/log retention · one PostgreSQL instance for prod · merge CI node into workers · defer/drop Octavia (NodePort) · replace Kyverno with native ValidatingAdmissionPolicy (~0.45 GB, loses image-signature checks) | P4 |
| B6 | Add `net01` (dedicated network node) | only if ≥ 1.5 GB spare after A2 | P7 |
| B17 | Own Kolla images: Kolla's `quay.io/openstack.kolla` images are "meant only for testing" (ADR-0054 Updates). `kolla-build` from the pinned commit in CI, pushed to a registry of akasha's (GHCR?), signed (cosign) and with an SBOM; then `docker_registry` and `docker_namespace` change | build in CI · keep the test images | P4–P5 |
| B20 | A second site outside `insa`'s failure domain: the owner's spare laptop at home (4 threads, 3.7 GiB, 120 GB SSD, Debian 12 kept on LTS, Wi-Fi only, no battery seen), already on the tailnet. ADR-0015 asks for "a second scraper or a dead-man's-switch alert" outside that domain. Order chosen by the owner on 2026-11-29: (0) prepare it: lid switch ignored, BIOS "Power On with AC Attach", its Docker containers removed, a `tag:` with grants to named IP:ports only and policy tests, Ansible, an ADR; (1) an external watcher; (2) the monitoring centre at home, only if RAM runs short; (3) a third backup copy. Kolla can run its exporters without its Prometheus server (`enable_prometheus_server`, VERIFIED); a Prometheus core developer advises scraping only targets that share its failure domain ([Robust Perception](https://www.robustperception.io/dont-cross-the-screams-monitoring-across-failure-domains)) | (1) watcher, such as Gatus (about 20–100 MB): `insa` over Tailscale, the API VIP and its certificate's expiry, OpenBao `sys/health` (503 when sealed), the Watchdog of Kolla's Prometheus, its own heartbeat to healthchecks.io, notifications by ntfy or Telegram (answers C3) · (2) Prometheus server and Grafana at home, exporters only in the lab: about 0.3–0.5 GB less on `os-ctl01` (ESTIMATED), later a K8s agent with `remote_write` (B1); data and alerts depend on the link · (3) restic copy to a `rest-server --append-only` | P2 step 7d (owner, 2026-11-30, `os-ctl01` short of RAM after Octavia, ADR-0057 Updates): (0) ✅ 2026-12-03 (ADR-0058), (2) with Alertmanager ✅ 2026-12-04 (ADR-0059; about 105 MiB came back on `os-ctl01`), (1) ✅ 2026-12-04 (ADR-0060: healthchecks.io as dead man's switch, the blackbox exporter at home, alerts to Discord); P4: (2) for K3s; after P2: (3) |
| B21 | Gaps in the lab's metrics when the home node's link drops: accepted until P5 (owner, 2026-12-18, ADR-0059 Updates, with two weeks of measures: 1.6 % of the time without the Tailscale outage of 2026-12-17) | keep the gaps · the collector planned in K3s (Alloy) also scrapes OpenStack and sends to the home node with `remote_write`, buffering while the link is down (the home Prometheus must then listen on the tailnet, authenticate it and accept late samples) | P5, with the collector; earlier if the link is down over 5 % of a month or an incident cannot be explained for lack of metrics |
| B25 | Alerting on OpenBao's audit log: a login of the AppRole `runner` from another address, a denied request, logins at odd rates (ADR-0070) | a script on `core` reading the audit log into healthchecks.io · ship the log to the home node's monitoring · read it by hand after each incident | P3–P5 |
| B28 | Where NovaShop's images are built. ADR-0013 planned ARC runners and BuildKit on a tainted node `k3s-ci-1` of the cluster (2 GiB, a fifth of the guests' RAM); P4 does not create it (owner, 2026-12-18): it would have no work before P5, and with it both computes are full, so that the server could not be migrated | GitHub-hosted runners: no RAM of the lab, no build code in the cluster, free for public repositories · the CI node with ARC: shows self-operated runners, against GitHub's advice for public repositories. **Weigh it against the original goal** "CI/CD running *inside* the Kubernetes clusters" (overview §0): the first option leaves it for the builds, only the deployment (Argo CD) would stay inside | owner, P5, with the memory measured in P4 (B1) |
| B29 | How K3s is upgraded once applications run. The playbook restarts the server, then both workers together, without draining them (step of 2026-12-22, ADR-0075 Updates): fine on an empty cluster, since pods keep running while K3s restarts (K3s docs), but both workers then stop being managed at the same time | the playbook with one worker at a time (`serial: 1`) and `kubectl drain` before each · Rancher's system-upgrade-controller (plans in the cluster, one node at a time, drain), usual for many clusters | owner, before P5 |
| B30 | Whether `insa` should swap the lab's memory less. On 2026-12-26 it held 1.6 GiB of it in swap (`os-ctl01` 723 MiB, `os-cmp02` 342 MiB), with `swappiness` 60, Debian's default; a page brought back from swap made `os-cmp01` panic (ADR-0078, fixed on the computes by `no-kvmapf`). A swapped page still slows the VM that needs it. `swappiness` is host-wide, so not akasha's to set (ADR-0027) | keep it · ask the school for a lower `swappiness` · locked memory for some VMs (ADR-0078: the OOM killer then acts sooner) | P7 |
| B31 | CI depends on Ansible Galaxy: on 2026-12-26 it answered 503 for hours, and every pull request failed its lint at the collections' install, before any check ran. The collections are pinned by version but downloaded at each run | keep it and wait · install them from their GitHub repositories (git or release tarballs, pinned by commit or SHA-256) · cache them in the workflow · vendor them in the repository | P4/P5 |
| B32 | A floating IP for the ingress: the project `k8s` may hold 4 (`quotas.tf`, "the ingress' load balancer, spare"); the server and, since ADR-0079, the two workers use 3, so the ingress takes the last one and no spare is left. Step 4g-2a could make one load balancer, not two as in step 4e-3 | raise the quota to 5 or 6 (tofu-l2) · keep 4 and give up a worker's floating IP (ADR-0079) · keep 4, one load balancer at a time in tests | before P5 |
| B33 | The K3s VMs' clock after a pause: kvm-clock stops with the vCPUs, so a paused or frozen VM comes back behind by as long. Without qemu-guest-agent in the VM, Nova's time sync at `unpause` does nothing, and systemd-timesyncd, polling every 34 minutes, does not notice (step 4g-2a: 187 s, until timesyncd was restarted). A live migration pauses the VM too, briefly | qemu-guest-agent in the VMs and `hw_qemu_guest_agent` on the image (Nova then sets the time; the agent also lets the host run commands in the guest) · chrony instead of timesyncd · keep, and restart timesyncd after a pause (runbook) | P4, before step 4g-2c |
| B34 | Fencing a lost worker: its pods with a volume wait as long as it is off, until someone adds the `out-of-service` taint once the VM is known to be off, or deletes the Node (step 4g-2b; by hand in the runbook). P5 puts PostgreSQL on Cinder volumes | by hand, from `TargetDown` and the runbook · Medik8s Node Healthcheck with Fence Agents Remediation (its OpenStack agent to check) · a small job of akasha that checks Nova's `SHUTOFF`, or stops the VM, then adds the taint · Cluster API's MachineHealthCheck, if it ever manages the nodes | before P5 |

## C. Questions never discussed yet

| # | Question | Phase |
|---|---|---|
| C1 | Should the NovaShop demo be reachable from the Internet (e.g. a tunnel) for the portfolio, or only through Tailscale? | P6 |
| C2 | Is there a real domain name (for public TLS / DNS-01), or only `akasha.internal`? | P5 |
| C3 | Retention targets for metrics and logs? (Where alerts go: answered by ADR-0060, a Discord channel.) | P5/P7 |
| C4 | Report Kolla-Ansible's sysctl default upstream? `kolla_sysctl_conf_path` defaults to `/etc/sysctl.conf`, which Debian 13 no longer reads at boot (ADR-0063). An outward post under the owner's account: Claude may draft it, the owner decides and sends | any |
| C9 | Every boot of a compute logs two kernel `WARNING`s at `include/net/ip_tunnels.h:707`, in `geneve_udp_encap_recv` and in Open vSwitch's `validate_and_copy_set_tun` (serial console, kernels 6.12.121 and 6.12.122). Not the cause of the panic of ADR-0078. A known kernel issue, harmless, or a sign of a tunnel option OVN sends? | P4/P7 |

## D. Facts to re-check right before use

Versions and prices move fast; the research notes date from 2026-11-08. Re-check at least:
kolla-ansible 22.x, K3s channel, cloud-provider-openstack chart, ARC, Argo CD, OpenBao,
`dmacvicar/libvirt`, OpenStack provider, Loki chart changes, AWS S3 pricing.
