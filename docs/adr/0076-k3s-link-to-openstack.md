---
status: accepted
date: 2026-12-19
decision-makers: dhuy21
---

# The K3s cluster's link to OpenStack: how it is installed, its credential, its firewall

## Context and Problem Statement

The cluster of [ADR-0075](0075-k3s-installation-and-hardening.md) does not know that it runs on
OpenStack: its nodes wait to be initialised, CoreDNS is `Pending`, and no application can get a
volume or an address. [ADR-0010](0010-kubernetes-on-openstack.md) chose the two programs that do
this, both from `kubernetes/cloud-provider-openstack`: the cloud controller manager (nodes, load
balancers through Octavia's OVN provider) and the Cinder CSI driver (volumes). Open points:
* who installs their Helm charts, before any GitOps tool exists (Argo CD comes in P5 and needs
  CoreDNS, which needs the first program);
* how the credential of `k3s-cloud` ([ADR-0066](0066-l2-openstack-resources.md)) gets from OpenBao to
  the cluster;
* who opens the workers' firewall for the load balancers.

Goals served (architecture overview §0): OpenStack in the place of a paid public cloud. None is left.

## Considered Options

* **Installation:** **K3s' own Helm controller** · Helm from the laptop.
* **The load balancers' openings:** **OpenTofu, the NodePort range from known sources** · the cloud
  provider, one security group per service.

## Decision Outcome

Chosen by the owner on 2026-12-19 (the options in bold). Three steps: 4e-1 the cloud provider, 4e-2
the volumes, 4e-3 the load balancers.

* **Installation.** The role `k3s_cloud` writes `HelmChart` manifests in K3s' manifests directory. The
  charts' archives are downloaded by Ansible against a pinned SHA-256 and put into the manifests;
  images are named by digest. `bootstrap: true` lets the first chart install itself on nodes that are
  not initialised, which is what this K3s field is for.
* **The credential** goes from OpenBao to the playbook through two environment variables of the
  laptop's shell, then through the Kubernetes API into the Secret `kube-system/cloud-config`, encrypted
  in etcd. No file holds it, on the laptop or on the server. A run without the variables keeps the
  Secret; a first install without them stops and says so. The names are not OpenStack's usual
  `OS_*`, which may still hold another user's credential.
* **The order** is server, cloud provider, workers: a K3s agent tells systemd that it is up only once
  its node is initialised. The workers' unit is back to K3s' own `Type=notify` (ADR-0075).
* **DNS.** The pods use the node's resolver, not CoreDNS, which cannot run before them.
* **The firewall** stays in OpenTofu (4e-3). With `manage-security-groups`, the cloud provider would
  add groups to ports whose groups OpenTofu sets: the next apply would remove them and cut the
  application. With OVN it would also open each service to everyone unless the service says otherwise
  (VERIFIED in its source).

### Consequences

* Good, because a cluster built from zero gets its cloud provider back with one command.
* Good, because the cluster does not need OpenStack's APIs to run: without them, only new volumes,
  load balancers and nodes wait.
* Bad, because the credential can delete everything in the project `k8s`, and whoever is root on the
  server reads it. The workers do not have it (Updates, step 4e-2).
* Bad, because every volume goes through `os-ctl01` (Cinder LVM, ADR-0041): while it is down, an
  application with a volume waits, then gets disk errors (INFERRED; tested in step 4g).
* Bad, because a Nova server deleted by mistake also disappears from Kubernetes' nodes: the usual
  behaviour of a cloud provider.
* Compared with the industry: RKE2, Rancher and Cluster API also install the cloud provider when the
  cluster is created, before GitOps (INFERRED for the details). Large clouds let the provider manage
  the firewall; keeping it in code is usual where a tool already owns it.

### Confirmation

Before the lab, on two throwaway VMs with a stand-in for Keystone, Nova and Neutron: from the state of
the lab today, and from zero (65 s); nodes initialised, CoreDNS running, cluster and lab names resolved
by a pod; a run without credentials refused on a cluster that has none, harmless on one that has;
new credentials restart the provider; the secret found in no log and no file; with the APIs stopped and
both machines rebooted, the cluster comes back and the provider retries.

On the lab: runbook [k3s.md](../runbooks/k3s.md), "The link to OpenStack".

## More Information

* The cloud provider's options:
  https://github.com/kubernetes/cloud-provider-openstack/blob/v1.37.1/docs/openstack-cloud-controller-manager/using-openstack-cloud-controller-manager.md
* K3s' Helm controller: https://docs.k3s.io/add-ons/helm
* Related: ADR-0010, ADR-0057, ADR-0066, ADR-0074, ADR-0075.

## Updates

* 2026-12-19 (P4 step 4e-1 done on the lab): the three nodes have their `openstack:///` identity and
  their flavor's name, no taint `uninitialized` is left; CoreDNS and metrics-server run. A pod resolves
  a name of the cluster, `api.akasha.internal` and a name of the Internet. This is the first use of the
  credential `k3s-cloud` and of the path opened in step 4b by a program of the cluster.
* 2026-12-20 (P4 step 4e-2, the volumes; chosen by the owner):
  * **The credential stays off the workers.** The CSI driver's chart mounts one source on every node,
    and upstream's own manifests do the same, but only the controller part logs in to OpenStack
    (VERIFIED: `cmd/cinder-csi-plugin/main.go` v1.37.1). The chart therefore reads the host's
    `/etc/config`: the role fills it on the server, for root only, from the Secret; on a worker it is
    empty. This departs from "no file holds it" above: the server's disk already holds etcd and the key
    that decrypts it, so root there gains nothing new. Stricter than most installations. To go back to
    the Secret once the chart accepts one per part:
    https://github.com/kubernetes/cloud-provider-openstack/pull/3307
  * **One class, `cinder`, the default one:** the volume is deleted with its claim, as with the clouds'
    default classes. A class that keeps volumes is decided in P5 with PostgreSQL and its backups.
  * **No snapshots:** they need more software and would be on the disk of the volumes.
  * **Growing a volume in use** may interrupt its input and output: Cinder exports with `tgtadm` and
    reloads the target by force (`cinder/volume/targets/iscsi.py`, `extend_target`, `stable/2026.1`).
  * Checked before the lab on two throwaway VMs, with a stand-in for Cinder that plugs real disks into
    them: from the state of the lab and from zero (80 s); data read again after the pod changed node;
    a volume grown with the pod stopped and running; the volume gone with its claim; new credentials
    taken over; no credential on the worker nor in the logs; a second run restarts nothing. The stand-in
    has no iSCSI: what growing a volume in use does to it is for the lab.
* 2026-12-20 (P4 step 4e-2 done on the lab):
  * A line written on worker 1 was read on worker 2. Pod ready 15 s after the claim, 21 s after the
    move to the other worker.
  * 1 to 2 GB with the pod stopped, 2 to 3 GB while it wrote 4 KB every second: 83 writes, no error,
    2 s at most between two writes (1 s is the pause of the test), new size seen after 69 s. The
    interruption feared above did not show; one light test, not a busy database.
  * Claim deleted: no PV and no attachment left 30 s later. Seen from the cluster; the list of volumes
    in Cinder, looked at in step 4e-3, was empty.
* 2026-12-20 (P4 step 4e-3, the load balancers; plan approved by the owner):
  * **The firewall** as chosen above: the NodePort range on the workers, from the laptop and from
    `k8s-net`, where OVN's health checks have an address that Neutron picks. It is the same for every
    Service: without `manage-security-groups`, `loadBalancerSourceRanges` is ignored with OVN (VERIFIED:
    `pkg/openstack/loadbalancer.go` v1.37.1).
  * **The server is no member** of the load balancers: Kubernetes' own label
    `node.kubernetes.io/exclude-from-external-load-balancers`, which kubeadm sets on control planes too.
  * **A worker lost**, on a throwaway K3s without OVN, asking the surviving worker: with
    `externalTrafficPolicy: Cluster` some requests failed for 49 s, until Kubernetes saw the node as lost;
    with `Local`, none. OVN's own detection comes on top, three checks 5 s apart.
  * **Octavia's member status after a live migration** (open question B24: seen reversed once, ADR-0065
    Updates, traffic right): accepted, not reproduced. The workers, the only members, cannot be
    live-migrated (ADR-0074), and the cloud provider does not read this status (VERIFIED in its source).
    To open again with a third compute, or with an alert that reads it.
* 2026-12-20 (P4 step 4e-3 done on the lab), one page, two pods on two workers, two load balancers:
  * Addresses given in 11 s; 20 requests on each load balancer, all answered, by both workers; closed
    from the bastion. The pod sees the laptop as `10.255.255.1`: OVN keeps the client's address.
  * Worker 1 cut (`poweroff -ff`), one request a second: `Cluster` 11 failed of 99, the last one 43 s
    after; `Local` 0 of 119. OVN did not need its three missed checks, perhaps because the VM's port
    leaves the compute with the VM (INFERRED). A worker that hangs with its port still there is not
    tested: step 4g.
  * Worker 1 started again: no failed request of 39 on either, both workers answer again.
  * Services deleted: no load balancer's port and no floating IP left.
  * For P5: `Local` is the better start for the ingress, with a pod of it on each worker.
* 2027-01-01 (P4 step 4g-2a, a worker that hangs; plan approved by the owner): `openstack server pause
  k3s-worker-1` for 3 minutes (libvirt's `virDomainSuspend`: the vCPUs stop, the port stays bound),
  one page on two workers behind one load balancer with `Local` (one floating IP left, open question
  B32), one request a second from the laptop:
  * OVN's health monitor (the cloud provider's defaults: TCP to the NodePort, 5 s apart, 3 s timeout,
    down after 3 failures; VERIFIED in `pkg/openstack/openstack.go` v1.37.1 and ovn-octavia-provider's
    `driver.py` stable/2026.1) took the worker out 21 to 27 s after the pause (Octavia read every 5 to
    6 s): 7 requests failed of 151, between 5 and 25 s, none after.
  * The node `Unknown` after 42 s (50 s after the kubelet's last renewal of its lease, every 10 s), no
    eviction (300 s). After `unpause`: the member `ONLINE` after 4 s, the node `Ready` after 11 s, the
    same two pods, no alert at home.
  * 2 requests failed of 58, between 3 and 6 s after `unpause`. The agent's journal shows every watch
    of the worker (EndpointSlices included) ended and its connection to the server dialled again 1 to
    5 s after it ran again. Likely (INFERRED: K3s does not log kube-proxy's rule syncs at its default
    level): kube-proxy read the pods marked not ready during the pause and dropped the NodePort's
    traffic (`Local`, no ready pod on the node) until the kubelet set them ready again. For P5: an
    ingress pod on a worker that comes back may fail a few seconds of requests.
  * The worker's clock: kvm-clock stops with the vCPUs, so it came back 187 s behind. Without
    qemu-guest-agent in the VM, Nova's time sync at `unpause` does nothing; systemd-timesyncd, polling
    every 34 minutes, did not notice. A restart of timesyncd stepped it (+3 min 6.5 s): open question
    B33. Its poll interval was 34 minutes again some 3 minutes later, sooner than the hour expected
    (not looked into).
  * Seen before the test: the Cinder CSI node plugin on worker 1 had restarted 42 times, the last
    time 5 days 19 hours before, about when the server was rebuilt (step 4f-2, INFERRED); to look at
    in step 4g-2b, which uses a volume.
  * The cluster's events were gone (kept about an hour) when they were read after the cleanup; the
    runbook now reads them before it.
* 2027-01-01 (P4 step 4g-2b, a worker lost with a volume; plan approved by the owner): one pod of a
  Deployment on `k3s-worker-1` appending a numbered line a second to a 1 GiB Cinder volume, `sync`
  after each; `poweroff -ff` of the worker, 12 minutes of defaults, then the taint
  `node.kubernetes.io/out-of-service=nodeshutdown:NoExecute`:
  * Nova `SHUTOFF` 27 s after the poweroff, the node `NotReady` after 43 s, the pod evicted 300 s later;
    the new pod on worker 2 then waited with `Waiting for detach … Volume is already used by pod(s)`,
    the volume still attached to worker 1 at 12 minutes, 6 min 26 s after the eviction.
  * By default the volume is never freed while the node is off (VERIFIED, Kubernetes v1.37.4): the
    attach-detach controller starts its 6-minute force detach only for a volume no pod needs on that
    node (`reconciler.go` L172-221), and a pod still counts while its last status, written before the
    kubelet died, shows a running container (`populator.go` L187, `pkg/volume/util/util.go` L303).
    The cloud provider only adds `node.cloudprovider.kubernetes.io/shutdown:NoSchedule`, which no
    controller acts on. Same report: https://github.com/kubernetes/cloud-provider-openstack/issues/1354.
    The runbook said "Kubernetes waits 6 minutes": fixed.
  * The taint, added by the test only after Nova said `SHUTOFF` and the node was not `Ready`: the old
    pod force-deleted after 7 s (PodGC), the volume off worker 1 after 10 s and on worker 2 after 19 s
    (Nova detaches from a stopped VM), the new pod ready after 23 to 25 s.
  * No line lost: 314 lines from worker 1, the last one written about 1 s before the poweroff (the
    last read before it was line 312), numbered without a gap; worker 2 went on from 315.
  * Worker 1 started again: `Ready` after 23 s, the taint removed by hand, the cloud provider's and
    the node controller's taints gone by themselves, no `vdb` left on it, one attachment only in Cinder
    (worker 2). `TargetDown` of its node exporter reached Discord, then its resolution.
  * Who watches for this is open question B34: until then, the runbook's procedure by hand.
  * The Cinder CSI node plugin's old restarts (4g-2a): the last one of every container on the three
    nodes ended on 2026-12-26 between 18:19 and 18:20 UTC, `Unknown` with exit code 255, as when K3s
    is stopped under them: the restore of step 4f-2 (INFERRED). None since; 3 more with this reboot.
  * A pod of the CSI controller's old ReplicaSet (0 replicas wanted), started on 2026-12-20, was left
    `Failed` on the server: "Pod was rejected: Predicate NodeAffinity failed", likely when the
    server's kubelet started before its labels during step 4f-2 (INFERRED). Deleted by the owner; the
    controller itself ran, 1/1.
