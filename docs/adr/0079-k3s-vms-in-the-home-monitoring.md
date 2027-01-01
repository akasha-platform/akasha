---
status: accepted
date: 2026-12-26
decision-makers: dhuy21
---

# The K3s VMs in the home node's monitoring: a node exporter each, a floating IP per worker

## Context and Problem Statement

Step 4g tests failures of the cluster and measures its memory before P5 (open question B1). Nothing
watches the cluster yet: the home node's Prometheus scrapes the OpenStack nodes' exporters directly
on the management network, through `insa`'s subnet routes, one tailnet grant per address and port
([ADR-0059](0059-monitoring-at-home.md)). The K3s VMs run no exporter, the workers have no floating
IP, and the tailnet's policy lets only the owner's laptop reach `10.20.0.0/24`
([ADR-0074](0074-k3s-vms-disks-access-and-first-apply.md)). P5 brings kube-prometheus-stack and Alloy
into the cluster.

The owner chose two levels for step 4g-1, before P5: whether the cluster answers, and the resources of
its three VMs (CPU, memory, disk, network). Kubernetes' own metrics stay for P5. How do they reach the
home node?

Goals served (architecture overview §0): monitoring and operations; the home node watches from
outside `insa`'s failure domain ([ADR-0015](0015-observability-stack.md), ADR-0059).

## Considered Options

The node exporter runs on the three VMs in each option; the way out of the workers' metrics differs:

* **A floating IP per worker,** scraped directly by the home node, like the OpenStack nodes.
* **Federation:** a Prometheus on the server scrapes the three exporters on `k8s-net`; the home node
  scrapes its `/federate` through the server's floating IP.
* **Push:** an agent on the server (Prometheus in agent mode, or Alloy) sends `remote_write` to the
  home node.
* **Through the Kubernetes API**, `/api/v1/nodes/<node>:9100/proxy/metrics` with a token.

## Decision Outcome

Chosen by the owner on 2026-12-26: **a floating IP per worker**, and the API probed without a token.

* **OpenTofu (L3):** a floating IP on each worker's port, its address picked by Neutron (choosing it
  takes a role `tofu-l3` does not have); the group `k3s-node` accepts 9100/TCP from `10.255.255.1`,
  the tailnet behind `insa`. No new SSH path: the workers still accept 22 from the server only.
* **The VMs:** the upstream node exporter, pinned by version and SHA-256, after the cooldown
  ([ADR-0022](0022-pinned-toolchain.md)), as a systemd service of its own user, listening on the
  node's address on `k8s-net`.
* **The home node:** the three exporters in its scrape jobs, with the alerts it already has
  (`TargetDown`, `DiskSpaceLow`, `LabUnreachable`); its blackbox exporter probes
  `https://10.20.0.162:6443/readyz`, checks the certificate against K3s' own CA for the name
  `k8s.akasha.internal`, and counts 401 as an answer: K3s runs the API server with
  `--anonymous-auth=false` (VERIFIED: [K3s CIS self-assessment](https://docs.k3s.io/security/self-assessment-1.24)),
  so no token of the cluster is kept at home. A new alert, `K3sApiDown`, after 2 minutes.
* **The tailnet's policy** grants `tag:akasha-home` the three addresses on 9100 and the server on
  6443; the owner edits it.

It departs from ADR-0074 ("one floating IP, on the server").

### Consequences

* Good, because the cluster only gets the exporters, while its memory is short (B1).
* Good, because a dead server does not hide the workers: the failure tests of step 4g-2 stay visible.
* Good, because it is the way the OpenStack nodes are already watched, and every change is in what
  akasha owns, or in the owner's tailnet policy.
* Bad, because the exporters answer without authentication, as Kolla's do: the tailnet's devices with
  a grant read them, and so does whoever has a shell on `insa` (the same address, as ADR-0074 notes
  for 22 and 6443).
* Bad, because two more addresses of the external network are used, and the workers' outgoing
  traffic leaves with their floating IP instead of the project router's address. The router and
  `os-ctl01` accept the whole `10.20.0.0/24` (`router_firewall_ext_net`, `os_node_firewall`).
* Bad, because a 401 proves that the API answers over a valid certificate, not that it serves
  requests; P5's in-cluster monitoring sees more.
* Compared with the industry:
  * a central Prometheus pulling node exporters over a private path (VPN, peering) is the classic
    model; here the floating IPs are lab-internal addresses reached only through the tailnet, which
    plays that part (INFERRED);
  * federation is documented, but meant for aggregated series
    ([Prometheus docs](https://prometheus.io/docs/operating/federation)), and here it would lose the
    workers with the server and cost the server 80 to 150 MiB (ESTIMATED);
  * push with `remote_write` (Prometheus agent mode, Alloy, Mimir, Thanos) is today's usual way and
    P5's plan; now it would need a new path from the lab to the tailnet through `insa`'s firewall,
    and a write endpoint at home;
  * the API's node proxy needs `nodes/proxy`, which allows running commands in any container of the
    node even with `get` only
    ([Kubernetes docs](https://kubernetes.io/docs/reference/access-authn-authz/kubelet-authn-authz/),
    [Horizon3.ai](https://horizon3.ai/attack-research/when-read-only-isnt-k8s-nodes-proxy-get-to-rce/)).
    Kubernetes 1.36's finer permissions cover the kubelet's metrics, not port 9100.

### Confirmation

Step 4g-1: a plan of three additions and no change to the VMs; each exporter answers the laptop on
its floating IP, the workers still reach the outside; the home node's three targets are up and the
probe succeeds; a node exporter stopped on a worker for more than 5 minutes brings `TargetDown` to
Discord; a second run of each role changes nothing.

## More Information

* Related: ADR-0015, ADR-0022, ADR-0059, ADR-0060, ADR-0074, ADR-0076; open questions B1, B21.

## Updates

* 2027-01-01 (steps 4g-1c and 4g-1d done on the lab):
  * home_monitoring: the dry run showed the six expected changes only; the real run changed 6
    files and reloaded Prometheus, Alertmanager and the blackbox exporter; a second run changed
    nothing.
  * The home node's Prometheus: the three `k3s_node` targets and the `k3s-api` probe are up,
    `probe_success` is 1, the API's serving certificate expires in 359 days (K3s renews it),
    only `Watchdog` fires.
  * The node exporter of `k3s-worker-1` stopped at 11:42:01 UTC: `TargetDown` pending at
    11:43:34, firing at 11:48:46; Discord received it, then its resolution once the exporter was
    started again; the four targets up and only `Watchdog` after.

* 2026-12-31 (steps 4g-1a and 4g-1b done on the lab):
  * tofu-l3: 3 added, then No changes; the workers got 10.20.0.222 and 10.20.0.160 from Neutron;
    both still reach the Internet through their floating IPs.
  * The node exporters: 1.13.1 on the three VMs, 528 to 570 `node_` lines each from the laptop
    on the floating IPs, 24 to 26 MiB RSS each; a second run changed nothing; K3s untouched.
  * A dry run counts one more change on the server: `/var/cache/akasha` exists there already
    (role `k3s_backup`, same owner and mode), so the release is "downloaded" in check mode.
* 2026-12-29 (step 4g-1c, before the lab run):
  * Checked from the laptop: `/readyz` answers 401; the API's certificate passes K3s' server CA
    for `k8s.akasha.internal` and holds `IP:10.20.0.162`; the CA is the one of 2026-12-19, kept
    by the restore of step 4f-2.
  * The CA is committed as `infra/pki/k3s-server-ca.crt` (owner's choice), not read from the server
    at each run: the home node's role needs no access to the cluster. A cluster made from scratch
    has a new CA, and the probe fails until the file is replaced.
  * `K3sApiDown` waits **3 minutes**, not 2 (owner's choice): with 2, it fires on the same
    evaluation as `LabUnreachable` when the link to the lab drops, and Alertmanager may not inhibit
    it. A test of `rules_test.yml` fails with 2 minutes. kubernetes-mixin's `KubeAPIDown` waits
    15 minutes.
  * A 401 comes before any readiness check: the probe shows that the API answers with the right
    certificate, not that it is ready.
  * The VMs' floating IPs are `k3s_floating_ip` in the inventory; the role stops if one is missing
    or outside 10.20.0.0/24.
