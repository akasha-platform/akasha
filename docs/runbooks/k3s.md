# The K3s cluster

Design: [ADR-0010](../adr/0010-kubernetes-on-openstack.md),
[ADR-0075](../adr/0075-k3s-installation-and-hardening.md),
[ADR-0076](../adr/0076-k3s-link-to-openstack.md). The VMs:
[opentofu-l3.md](opentofu-l3.md).

| Part | Where |
|---|---|
| K3s' version and checksums | `infra/ansible/roles/k3s_node/defaults/main.yml` |
| The cluster's configuration | `infra/ansible/inventories/lab/group_vars/k3s_cluster.yml` |
| Admission and audit policies | `infra/ansible/roles/k3s_node/files/` |
| The link to OpenStack | `infra/ansible/roles/k3s_cloud/` |
| The playbook | `infra/ansible/playbooks/k3s.yml`, tags `base`, `k3s`, `cloud`, `verify`, `kubeconfig` |

**Never add `--diff` or `-v` to a real run**: the join tokens go through these tasks.

## Install, or apply a change

From the laptop, after `mise install` and the collections
(`uv run --locked ansible-galaxy collection install -r collections/requirements.yml -p collections`
in `infra/ansible`). Check the link to the lab first ([router.md](router.md), "Firewall and
forwarding").

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --check -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 -e "@$HOME/akasha-private/lab_vms.yml"
```

The dry run stops before the workers' K3s: the collection cannot simulate it on an empty machine.
The playbook ends with its own checks: every node `Ready` in the pinned version, Secrets encrypted,
two distinct tokens, the audit log written, a pod on the host's network refused.

**A second run** reports `changed=1` on the server and `changed=2` on each worker: the collection
always runs K3s' install script. What must not change is K3s' start time:

```bash
for h in k3s-server-1:k3s k3s-worker-1:k3s-agent k3s-worker-2:k3s-agent; do
  uv run --locked ansible ${h%%:*} -b -m ansible.builtin.command -a "systemctl show ${h##*:} -p ExecMainStartTimestamp -p NRestarts"
done
```

If the check of the clock fails (`ntp=no`): the VMs get the router's NTP server from Neutron's DHCP;
see `timedatectl timesync-status` on the VM and [router.md](router.md), "Check time".

## Access from the laptop

Once, the API's name:

```bash
grep -qF '# akasha (ADR-0075)' /etc/hosts \
  || echo '10.20.0.162 k8s.akasha.internal  # akasha (ADR-0075)' | sudo tee -a /etc/hosts >/dev/null
export KUBECONFIG=~/.kube/akasha.yaml
kubectl get nodes -o wide
kubectl get pods -A
```

`~/.kube/akasha.yaml` is the cluster's admin: never in the repository nor in a message. Lost or
outdated: run the playbook with `--tags kubeconfig`.

6443 is for the laptop only: `open` from it, `closed` from the bastion.

```bash
timeout 4 bash -c '</dev/tcp/10.20.0.162/6443' && echo "laptop: open"
ssh -o LogLevel=error debian@10.10.0.10 "timeout 4 bash -c '</dev/tcp/10.20.0.162/6443' 2>/dev/null && echo 'bastion: OPEN (wrong)' || echo 'bastion: closed'"
```

## The link to OpenStack

The cloud provider logs in as `k3s-cloud` ([opentofu-l3.md](opentofu-l3.md)). Its credential is needed
for a first install and to replace it, not on ordinary runs. In an OpenBao session
([opentofu-l2.md](opentofu-l2.md), "Every session", which gives `$ADMIN`), in the shell that will run
the playbook:

```bash
eval "$(BAO_TOKEN="$ADMIN" bao kv get -format=json kv/openstack/k3s-cloud | python3 -c 'import json,shlex,sys; d=json.load(sys.stdin)["data"]["data"]; print("export K3S_CLOUD_CREDENTIAL_ID=" + shlex.quote(d["id"]) + " K3S_CLOUD_CREDENTIAL_SECRET=" + shlex.quote(d["secret"]))')"
test -n "$K3S_CLOUD_CREDENTIAL_SECRET" && echo "credential ok"
# then the playbook ("Install, or apply a change"), and:
unset K3S_CLOUD_CREDENTIAL_ID K3S_CLOUD_CREDENTIAL_SECRET
```

Check:

```bash
kubectl get nodes -o custom-columns='NAME:.metadata.name,ID:.spec.providerID,TAINTS:.spec.taints[*].key'   # openstack:///<id>; no "uninitialized"
kubectl get pods -A                                                                                        # CoreDNS Running
kubectl -n kube-system logs ds/openstack-cloud-controller-manager --tail=20
```

- **Symptom:** nodes stay `uninitialized`, or the playbook stops at "Wait until OpenStack's cloud
  provider has initialised the server's node".
- **Diagnosis:** the logs above. `401`: wrong credential. `connection refused` or a timeout: OpenStack's
  APIs or the path to them ([opentofu-l3.md](opentofu-l3.md), "The path from the cluster to the APIs").
  Instance not found: the node's name is not the Nova server's. No pod at all:
  `kubectl -n kube-system logs job/helm-install-openstack-cloud-controller-manager`.

A new version of the cloud provider has the minor version of Kubernetes: change both charts' versions and
SHA-256 and the images' digests in the role's defaults, together with K3s' minor version.

## Volumes

A claim (PVC) gets a Cinder volume from the class `cinder`, the default one. The volume is created when
the first pod uses the claim, follows the pod to another node, and is **deleted with the claim**, data
included. The project's quota: 10 volumes, 100 GiB. A volume is attached to one node at a time. All of
them are served by `os-ctl01`: before restarting it, stop the pods that have a volume.

The credentials for this are in `/etc/config` on the server, written by the playbook from the Secret;
on a worker the directory is empty, and the line `Failed to open OpenStack configuration file` in the log
of its `nodeplugin` pod is normal.

Test, from one worker to the other:

```bash
export KUBECONFIG=~/.kube/akasha.yaml
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: akasha-vol, namespace: default}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
EOF
vol_pod() { kubectl apply -f - <<EOF && kubectl wait pod/akasha-vol --for=condition=Ready --timeout=180s
apiVersion: v1
kind: Pod
metadata: {name: akasha-vol, namespace: default}
spec:
  nodeSelector: {kubernetes.io/hostname: $1}
  automountServiceAccountToken: false
  terminationGracePeriodSeconds: 1
  securityContext: {runAsNonRoot: true, runAsUser: 65534, fsGroup: 65534, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: sh
      image: busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028  # 1.37
      command: [sleep, "3600"]
      securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
      volumeMounts: [{name: data, mountPath: /data}]
  volumes: [{name: data, persistentVolumeClaim: {claimName: akasha-vol}}]
EOF
}
vol_pod k3s-worker-1 && kubectl exec akasha-vol -- sh -c 'echo "written on worker 1, $(date)" > /data/f; sync; cat /data/f'
kubectl delete pod akasha-vol
vol_pod k3s-worker-2 && kubectl exec akasha-vol -- cat /data/f      # the same line
kubectl delete pod akasha-vol; kubectl delete pvc akasha-vol
sleep 30; kubectl get pv                                            # none left
```

**A bigger volume:** raise `spec.resources.requests.storage` of the claim; it never shrinks. The
pod can go on running; it sees the new size after one to two minutes. Cinder's source warns of an "IO
disruption" at that moment; measured on 2026-12-20 with a small write every second: no error, 2 s
at most between two writes. A busy database has not been tried: grow its volume at a quiet time, after
a backup.

- **Symptom:** a claim stays `Pending`, or a pod stays in `ContainerCreating`.
- **Diagnosis:** `kubectl describe` on the claim and the pod. `WaitForFirstConsumer`: normal, no pod uses
  the claim yet. A quota error: delete claims or raise it in `l2-openstack-resources`. Otherwise
  `kubectl -n kube-system logs deploy/openstack-cinder-csi-controllerplugin -c cinder-csi-plugin --tail=20`.
  `Multi-Attach error` or `Waiting for detach`: the volume is still on the node the pod left. On a node
  that died, Kubernetes never frees it by itself: "A worker lost with a volume" below.

**A worker lost with a volume.** Its pods are evicted 5 minutes after it went `NotReady`, but their
volumes stay attached to it as long as it is off: the new pods wait (step 4g-2b, ADR-0076 Updates).
Once the VM is known to be off, the taint `out-of-service` tells Kubernetes so: it deletes the old
pods and moves their volumes at once (25 s on 2027-01-01). **Never on a VM that may still run or is
restarting:** its disks would be taken away while it writes to them. A worker that hangs (`ACTIVE`
but `NotReady`) is stopped first, `$A server stop`. With `$A` of the section "Load balancers":

```bash
N=k3s-worker-1                                                                           # the lost node
$A server show $N -f value -c status                                                     # SHUTOFF, else stop here
kubectl get node $N -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'; echo  # Unknown or False
kubectl taint nodes $N node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
sleep 60; kubectl get pods -A -o wide | grep -v Running; kubectl get volumeattachment   # its volumes on the other worker
```

Then the VM started again (`$A server start $N`), and once the node is `Ready`, the taint removed; the
other taints go by themselves:

```bash
kubectl wait node/$N --for=condition=Ready --timeout=300s && kubectl taint nodes $N node.kubernetes.io/out-of-service=nodeshutdown:NoExecute-
kubectl get node $N -o jsonpath='{.spec.taints}'; echo                                  # nothing
```

Test (step 4g-2b), in a session of [opentofu-l3.md](opentofu-l3.md) ("Every session"): a claim and one
pod writing a numbered line a second, with `sync`, preferably on worker 1:

```bash
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: akasha-vol, namespace: default}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: akasha-writer, namespace: default}
spec:
  replicas: 1
  strategy: {type: Recreate}
  selector: {matchLabels: {app: akasha-writer}}
  template:
    metadata: {labels: {app: akasha-writer}}
    spec:
      affinity:
        nodeAffinity:
          preferredDuringSchedulingIgnoredDuringExecution:
            - {weight: 100, preference: {matchExpressions: [{key: kubernetes.io/hostname, operator: In, values: [k3s-worker-1]}]}}
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 1
      securityContext: {runAsNonRoot: true, runAsUser: 65534, fsGroup: 65534, seccompProfile: {type: RuntimeDefault}}
      containers:
        - name: writer
          image: busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028  # 1.37
          command: [sh, -c, 'if [ -f /data/log ]; then i=$(wc -l < /data/log); else i=0; fi; while :; do i=$((i+1)); echo "$i $(date -u +%T) $NODE" >> /data/log; sync; sleep 1; done']
          env: [{name: NODE, valueFrom: {fieldRef: {fieldPath: spec.nodeName}}}]
          securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
          volumeMounts: [{name: data, mountPath: /data}]
      volumes: [{name: data, persistentVolumeClaim: {claimName: akasha-vol}}]
EOF
kubectl rollout status deploy/akasha-writer --timeout=180s
OLD=$(kubectl get pods -l app=akasha-writer -o jsonpath='{.items[0].metadata.name}')
```

Then the line seen last, the worker cut, and the procedure above after 12 minutes of defaults. Once
the new pod is ready, the events first (kept about an hour), then the data, read by the new pod:

```bash
OBS=$(kubectl exec "$OLD" -- tail -n 1 /data/log)
ssh -o LogLevel=error -o ServerAliveInterval=2 -o ServerAliveCountMax=2 -J debian@10.20.0.162 debian@192.168.10.21 'sudo poweroff -ff'
# ... 12 minutes, then the taint as above ...
kubectl get events -n default --sort-by=.lastTimestamp | tail -n 25    # Waiting for detach, then SuccessfulAttachVolume
NEW=$(kubectl get pods -l app=akasha-writer -o jsonpath='{range .items[?(@.spec.nodeName=="k3s-worker-2")]}{.metadata.name}{end}')
kubectl exec "$NEW" -- cat /data/log | awk -v obs="$OBS" '{ if ($1 != NR) bad++; if ($3=="k3s-worker-1") l1=$1 " " $2 }
  END { print "lines", NR ", out of order", bad+0, "| last of worker-1:", l1, "| seen before the cut:", obs }'
```

On 2027-01-01: Nova `SHUTOFF` after 27 s, `NotReady` after 43 s, the new pod created 300 s later and
still waiting at 12 minutes; with the taint, ready after 25 s; 314 lines from worker 1 (312 seen
before the cut), none out of order. Then the VM started, the taint removed, and, all gone from Cinder:

```bash
kubectl delete deploy/akasha-writer pvc/akasha-vol
sleep 30; kubectl get volumeattachment,pv; $A volume list    # nothing
```

## Load balancers

A Service of type `LoadBalancer` gets a load balancer of OVN and a floating IP; both go away with it.
Connections go to a port between 30000 and 32767 (NodePort) of the workers, never of the server. The
project's quota: 3 load balancers, 4 floating IPs; the server and the two workers hold 3 of them (ADR-0079),
so one load balancer at a time: apply only one of the two Services below (open question B32).

Who may connect is the workers' security group in `l3-k8s`, the same for every Service: the laptop only.
`loadBalancerSourceRanges` in a Service has **no effect** here; a warning event says so.

Test: one page, two pods on two workers, behind two load balancers, one per `externalTrafficPolicy`.
`Cluster`: a worker may pass the connection on to a pod of the other worker. `Local`: only to its own pods.

```bash
export KUBECONFIG=~/.kube/akasha.yaml
kubectl apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata: {name: akasha-web, namespace: default}
spec:
  replicas: 2
  selector: {matchLabels: {app: akasha-web}}
  template:
    metadata: {labels: {app: akasha-web}}
    spec:
      topologySpreadConstraints:
        - {maxSkew: 1, topologyKey: kubernetes.io/hostname, whenUnsatisfiable: DoNotSchedule, labelSelector: {matchLabels: {app: akasha-web}}}
      automountServiceAccountToken: false
      terminationGracePeriodSeconds: 1
      securityContext: {runAsNonRoot: true, runAsUser: 65534, seccompProfile: {type: RuntimeDefault}}
      containers:
        - name: web
          image: busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028  # 1.37
          command: [sh, -c, "mkdir -p /tmp/w && echo \"akasha, from $NODE\" > /tmp/w/index.html && exec httpd -f -v -p 8080 -h /tmp/w"]
          env: [{name: NODE, valueFrom: {fieldRef: {fieldPath: spec.nodeName}}}]
          readinessProbe: {tcpSocket: {port: 8080}, periodSeconds: 5}
          securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
---
apiVersion: v1
kind: Service
metadata: {name: akasha-web-cluster, namespace: default}
spec: {type: LoadBalancer, externalTrafficPolicy: Cluster, selector: {app: akasha-web}, ports: [{port: 80, targetPort: 8080}]}
---
apiVersion: v1
kind: Service
metadata: {name: akasha-web-local, namespace: default}
spec: {type: LoadBalancer, externalTrafficPolicy: Local, selector: {app: akasha-web}, ports: [{port: 80, targetPort: 8080}]}
EOF
kubectl rollout status deploy/akasha-web --timeout=120s
kubectl wait svc/akasha-web-cluster svc/akasha-web-local --for=jsonpath='{.status.loadBalancer.ingress[0].ip}' --timeout=180s
lb() { kubectl get svc "akasha-web-$1" -o jsonpath='{.status.loadBalancer.ingress[0].ip}'; }
C=$(lb cluster); L=$(lb local); echo "cluster $C, local $L"
sleep 20    # the first health checks
for ip in $C $L; do echo "== $ip"; for i in $(seq 20); do curl -s -m 3 http://$ip/ || echo "no answer"; done | sort | uniq -c; done   # both workers, no "no answer"
ssh -o LogLevel=error debian@10.10.0.10 "timeout 4 bash -c '</dev/tcp/$C/80' 2>/dev/null && echo 'bastion: OPEN (wrong)' || echo 'bastion: closed'"
```

**A worker lost.** `poweroff -ff` cuts worker 1 at once, like a power failure; the requests go on from the
laptop, one a second on each load balancer:

```bash
T=$(mktemp -d)
probe() { while :; do printf '%s %s %s\n' "$(date +%s)" "$1" "$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://$2/")"; sleep 1; done >> "$T/log"; }
sum() { awk -v t="$1" '$1>=t {n[$2]++; if ($3!="200") {f[$2]++; last[$2]=$1-t}} END {for (k in n) printf "%s: %d requests, %d failed, last failure %d s after\n", k, n[k], f[k], last[k]}' "$T/log" | sort; }
probe cluster "$C" & P1=$!; probe local "$L" & P2=$!
sleep 10; T0=$(date +%s)
ssh -o LogLevel=error -o ServerAliveInterval=2 -o ServerAliveCountMax=2 -J debian@10.20.0.162 debian@192.168.10.21 'sudo poweroff -ff'
sleep 120; kubectl get nodes; kubectl get pods -l app=akasha-web -o wide; sum "$T0"
```

On 2026-12-20: `cluster` 11 failed of 99, the last one after 43 s; `local` none of 119.

Start it again from a session of [opentofu-l3.md](opentofu-l3.md) ("Every session"), then back in the
first terminal, still probing:

```bash
A="uv run --isolated --locked --only-group openstack --quiet openstack --os-auth-type v3applicationcredential --os-auth-url https://api.akasha.internal:5000/v3 --os-region-name RegionOne --os-interface public --os-cacert infra/pki/akasha-root-ca.crt"
$A server start k3s-worker-1
```

```bash
T1=$(date +%s); kubectl wait node/k3s-worker-1 --for=condition=Ready --timeout=180s
kubectl rollout status deploy/akasha-web --timeout=120s; sleep 30
sum "$T1"; kill $P1 $P2; rm -r "${T:?}"
for ip in $C $L; do for i in $(seq 20); do curl -s -m 3 http://$ip/; done | sort | uniq -c; done
```

**A worker that hangs** (step 4g-2a). `openstack server pause` stops the VM's vCPUs and keeps its port:
OVN must see it by its own health checks. The manifest above without `akasha-web-cluster`, `$L` its
address, `$A` as above in a session of [opentofu-l3.md](opentofu-l3.md) ("Every session"; its OpenBao
part can be closed once the credential is exported). One request a second, Octavia's member status and
the node's `Ready` logged, the worker paused 3 minutes (below the eviction, 300 s after `Unknown`, and
`TargetDown`, 5 minutes):

```bash
POOL=$($A loadbalancer pool list --loadbalancer "$($A loadbalancer list -f value -c id -c name | awk '/akasha-web-local/ {print $1}')" -f value -c id)
T=$(mktemp -d); W="-o LogLevel=error -o ConnectTimeout=5 -J debian@10.20.0.162 debian@192.168.10.21"
req() { while :; do r=$(curl -s -m 2 "http://$L/" | sed -n 's/^akasha, from k3s-//p'); echo "$(date +%s) req ${r:-fail}"; sleep 1; done >> "$T/log"; }
mem() { while :; do o=$($A loadbalancer member list "$POOL" -f value -c name -c operating_status 2>/dev/null); t=$(date +%s); printf '%s\n' "$o" | sed "s/^/$t member /"; sleep 2; done >> "$T/log"; }
nod() { while :; do echo "$(date +%s) node $(kubectl get node k3s-worker-1 -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)"; sleep 2; done >> "$T/log"; }
req & P1=$!; mem & P2=$!; nod & P3=$!
sleep 15; $A server pause k3s-worker-1; T0=$(date +%s); sleep 180
$A server unpause k3s-worker-1; T1=$(date +%s)
echo "behind by $(( $(date +%s) - $(ssh $W 'date +%s') )) s"   # the time paused; the ssh adds about 2 s
# chrony steps it back by itself within about 90 s ("The clock" below, ADR-0080)
kubectl wait node/k3s-worker-1 --for=condition=Ready --timeout=180s; sleep 60; kill $P1 $P2 $P3
kubectl get events -A --sort-by=.lastTimestamp | grep -E 'k3s-worker-1|akasha-web'   # before the cleanup: kept about an hour
ssh $W "sudo journalctl -u k3s-agent --since @$((T0-20)) --until @$((T1+90)) --no-pager"  # its clock was behind until the restart
```

The summary, from the log:

```bash
awk -v t0="$T0" -v t1="$T1" '
  $2=="req" { p = ($1<t0) ? "1 before" : ($1<t1 ? "2 paused" : "3 after"); n[p]++
              if ($3=="fail") { f[p]++; if (!(p in a)) a[p]=$1-(p=="3 after"?t1:t0); z[p]=$1-(p=="3 after"?t1:t0) } }
  $2=="member" && $3=="k3s-worker-1" { if ($1>=t0 && $1<t1 && $4!="ONLINE" && md=="") md=($1-t0) " s after the pause (" $4 ")"
                                       if ($1>=t1 && $4=="ONLINE" && mu=="") mu=($1-t1) " s after the unpause" }
  $2=="node" { if ($1>=t0 && $1<t1 && $3!="True" && nd=="") nd=($1-t0) " s after the pause (" $3 ")"
               if ($1>=t1 && $3=="True" && nu=="") nu=($1-t1) " s after the unpause" }
  END { for (p in n) printf "requests %s: %d, failed %d%s\n", substr(p,3), n[p], f[p], (p in a) ? sprintf(", from %d s to %d s", a[p], z[p]) : ""
        print "member k3s-worker-1 down: " (md==""?"never":md) "; online again: " (mu==""?"not seen":mu)
        print "node k3s-worker-1 not Ready: " (nd==""?"never":nd) "; Ready again: " (nu==""?"not seen":nu) }' "$T/log" | sort
rm -r "${T:?}"
```

On 2027-01-01: the member down after 27 s, 7 requests failed of 151 until 25 s; the node `Unknown`
after 42 s; after `unpause`, 2 failed of 58 between 3 and 6 s, the member online after 4 s, the node
`Ready` after 11 s; the clock 187 s behind until timesyncd was restarted, before chrony (ADR-0076
Updates). If the block stops halfway, the worker may still be paused: `kill $P1 $P2 $P3; $A server
unpause k3s-worker-1`.

Delete everything; nothing of it may stay in OpenStack:

```bash
kubectl delete svc/akasha-web-cluster svc/akasha-web-local deploy/akasha-web
$A floating ip list --long -f value -c "Floating IP Address" -c Description   # in the session; the server's only
$A port list -f value -c Name                                                # the three nodes' and two without a name; no ovn-lb-…
```

The two ports without a name are Neutron's own: the router's and the metadata service's (INFERRED).

- **Symptom:** the Service stays without an address (`<pending>`).
- **Diagnosis:** `kubectl describe svc` (a quota error: 3 load balancers), then the cloud provider's log.
- **Symptom:** it has an address, nothing answers.
- **Diagnosis:** `kubectl get endpointslices` (no pod ready), then the two rules `Load balancers` of the
  workers' security group: without the second one, OVN takes both workers for dead.

## The clock (step 4g-2c-0)

Each VM runs chrony in place of systemd-timesyncd, role `vm_chrony` (ADR-0080): the router
`10.20.0.1` as only source, polled every 16 s, and the clock stepped at any update that
finds it more than 1 s off, so that a paused or frozen VM is right again by itself within a few
polls (ADR-0080 Updates). From `infra/ansible`, worker 2 first:

```bash
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags time --check -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags time --limit k3s-worker-2 -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags time -e "@$HOME/akasha-private/lab_vms.yml"   # a second run: changed=0
```

The role checks that chrony is synchronised to the router only, with `makestep 1 -1` and
`minpoll 4 maxpoll 4`. On a VM: `chronyc tracking` (the offset, `System time`) and `chronyc -n sources`
(`^*` before `10.20.0.1`).

- **Symptom:** the role stops at its last check, `sync=yes` missing.
- **Diagnosis:** `chronyc -n sources` on the VM: `^?` means no answer from the router (its
  `allow` list, role `router_time`, or the path through the project router).

## Live-migrate the server (step 4g-2c)

The server can move to the other compute while it runs, for the maintenance of a compute; the
workers cannot (hard anti-affinity). Only the admin may choose the destination: from a Kolla
session ([openstack-deploy.md](openstack-deploy.md), "A Kolla session"), on the bastion as `akasha`,
after a `git pull` of `~/akasha`. Not between 23:50 and 00:40 or 11:50 and 12:40 UTC: the etcd
snapshots at 00:00 and 12:00 and the backup at 00:30 and 12:30 would compete for the same disk.
First a snapshot and the backup (`Result=success`, as in "Restore the cluster on a new server").

```bash
cd ~/akasha/infra/kolla
O() { OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal mise exec -- uv run --locked openstack "$@"; }
S=$(O server list --all-projects --name '^k3s-server-1$' -f value -c ID)   # the admin finds it by ID only
O server list --all-projects --long -f value -c Name -c Host | grep k3s   # where each VM is
OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml mise exec -- uv run --locked python ~/akasha/infra/scripts/live_migrate.py "$S" os-cmp02
```

The script refuses to start unless the destination keeps at least 300 MiB once the server's memory
is there (the computes have no swap: their OOM killer would take the worker already there), prints
the commands to abort by hand, then every second the progress and the destination's memory. It
aborts below 250 MiB, when the memory cannot be read three times in a row, or after 300 s (a fourth
argument raises it, 600 once if a healthy migration was cut). It ends with `after: … on <host> …
completed`. `openstack server migrate --wait` would say "Complete" even after a failure: always
read the host.

On 2027-01-02: about 30 s each way; the API out for at most 1.4 s from a worker, 2.9 s through the
floating IP; K3s not restarted (ADR-0074 Updates). Then on each compute
`sudo docker exec nova_libvirt virsh list --all`: the server's domain runs on one of them only.

- **Symptom:** `after:` shows `failed` or `error`, the server still on its source.
- **Diagnosis:** Nova rolled it back; `O server event list "$S"` and `nova-compute`'s log on both
  computes. Nothing to undo.
- **Symptom:** the server `ERROR`, or its domain paused on the source.
- **Diagnosis:** `virsh list --all` on both computes first. A paused source with no domain on the
  destination: `virsh resume` it there (INFERRED: libvirt usually does). A domain running on one
  host: `O server set --state active "$S"`, then `O server show` must name that host.

## Node exporters (step 4g-1)

Each VM runs the upstream node exporter, role `vm_node_exporter` (ADR-0079): a hardened unit
`akasha-node-exporter.service` of the user `akasha-node-exp`, on the node's address and port 9100
only. The home node scrapes it through the floating IPs (the workers' from
`tofu output worker_floating_ips` in `l3-k8s`). From `infra/ansible`:

```bash
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags node_exporter --check -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags node_exporter -e "@$HOME/akasha-private/lab_vms.yml"   # a second run: changed=0
for a in 10.20.0.162 10.20.0.222 10.20.0.160; do
  curl -fsS -m 5 http://$a:9100/metrics | grep -c '^node_' | sed "s/^/$a: /"; done   # from the laptop: a few hundred lines each
```

The role checks the running version, the systemd collector and the only listening socket. A new
release: change the three pinned values here and in `home_monitoring` together (Renovate proposes
both).

The home node finds the VMs by their `k3s_floating_ip` in `inventories/lab/hosts.yml`: after a
tofu-l3 apply that changes a worker's floating IP, write the new one there and run the role
`home_monitoring` ([home-monitoring.md](home-monitoring.md)).

## The two tokens in OpenBao (once, after the install)

A snapshot of etcd is restored with both. The server's token encrypts the cluster's keys inside it;
the agents' token is recorded in it too, and a server started with another one fails at every
start after the restore (step 4f-2, ADR-0075 Updates). In an OpenBao
session ([opentofu-l2.md](opentofu-l2.md), "Every session", which gives `$ADMIN`); the token is
never on the screen:

```bash
BAO_TOKEN="$ADMIN" bao token capabilities kv/data/k3s/server-token | grep -q create && \
ssh -o LogLevel=error debian@10.20.0.162 'sudo cat /var/lib/rancher/k3s/server/token' \
  | python3 -c 'import json,sys; t=sys.stdin.read().strip(); assert t.startswith("K10"); print(json.dumps({"token": t}))' \
  | BAO_TOKEN="$ADMIN" bao kv put -cas=0 -format=json kv/k3s/server-token - \
  | python3 -c 'import json,sys; print("kv version", json.load(sys.stdin)["data"]["version"])'
# the same on both sides:
ssh -o LogLevel=error debian@10.20.0.162 'sudo cat /var/lib/rancher/k3s/server/token' | tr -d '\n' | sha256sum | cut -c1-12
BAO_TOKEN="$ADMIN" bao kv get -field=token kv/k3s/server-token | tr -d '\n' | sha256sum | cut -c1-12
```

The agents' token, the same way:

```bash
BAO_TOKEN="$ADMIN" bao token capabilities kv/data/k3s/agent-token | grep -q create && \
ssh -o LogLevel=error debian@10.20.0.162 'sudo cat /etc/rancher/k3s/agent-token' \
  | python3 -c 'import json,re,sys; t=sys.stdin.read().strip(); assert re.fullmatch("[0-9a-f]{64}", t); print(json.dumps({"token": t}))' \
  | BAO_TOKEN="$ADMIN" bao kv put -cas=0 -format=json kv/k3s/agent-token - \
  | python3 -c 'import json,sys; print("kv version", json.load(sys.stdin)["data"]["version"])'
ssh -o LogLevel=error debian@10.20.0.162 'sudo cat /etc/rancher/k3s/agent-token' | tr -d '\n' | sha256sum | cut -c1-12
BAO_TOKEN="$ADMIN" bao kv get -field=token kv/k3s/agent-token | tr -d '\n' | sha256sum | cut -c1-12
```

## Restore the cluster on a new server (step 4f-2)

When `k3s-server-1` is lost, or to prove that its backup works. The cluster stops for the whole
procedure; its audit log and journal are lost with the old VM. Rehearsed on throwaway VMs; each trap
named below was met there.

Needs, in one terminal: the session of [opentofu-l3.md](opentofu-l3.md) ("Every session": `$ADMIN`,
`$L3_TOKEN`, the OpenStack credential, the tunnel to OpenBao) and the `mb` filter of
[backups.md](backups.md); from the repository's root:

```bash
. ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
test -n "$ACCOUNT" -a -n "$BUCKET" -a -n "$BACKUP_BUCKET" && echo "mb ok"
S=debian@10.20.0.162; R=~/Documents/dev/Projets/akasha
# The admin token lives 1 hour (4 at most): renew it before each step that reads a token.
renew() { BAO_TOKEN="$ADMIN" bao token renew >/dev/null && echo "token ok"; }
```

The blocks use absolute paths (`$R`) and stop at the first failure: a block pasted in another
terminal or directory must fail, not half-run. An expired token cannot be renewed ("permission
denied"): after a break, log in again (the lines `ADMIN=` and `L3_TOKEN=` of "Every session"). The
VMs' security groups drop ICMP: measure the link on the router.

1. **Before anything is destroyed: a fresh snapshot, its off-site copy proved, the two tokens
   proved.** Stop before step 2 unless both lines of each pair match.

   ```bash
   ssh -o LogLevel=error $S 'sudo bash -s' <<'EOF' 2>&1 | mb
   set -euo pipefail
   d=/var/lib/rancher/k3s/server/db/snapshots
   k3s etcd-snapshot save >/dev/null 2>&1
   n=$(ls -t $d | head -1); [[ $n == on-demand-* ]] && [ -n "$(find $d/$n -mmin -2)" ] || { echo "no fresh snapshot"; exit 1; }
   systemctl start akasha-k3s-backup
   set -a; . /etc/akasha/k3s-backup/k3s.env; set +a
   id=$(restic snapshots --host k3s-server-1 --latest 1 --json | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["short_id"])')
   echo "N=$n ID=$id"
   sha256sum < "$d/$n" | cut -c1-16
   restic --no-lock dump "$id" "$d/$n" | sha256sum | cut -c1-16
   cat /var/lib/cloud/data/instance-id
   EOF
   renew
   for t in server-token:/var/lib/rancher/k3s/server/token agent-token:/etc/rancher/k3s/agent-token; do
     ssh -o LogLevel=error $S "sudo cat ${t#*:}" | tr -d '\n' | sha256sum | cut -c1-12
     BAO_TOKEN="$ADMIN" bao kv get -field=token kv/k3s/${t%%:*} | tr -d '\n' | sha256sum | cut -c1-12
   done
   N=on-demand-k3s-server-1-<number>; ID=<id>; OLD=<the old VM's instance-id>
   ```

   When the server is already lost, see "The server is already lost" below for `N` and `ID`.

   For a drill, two marks prove which moment comes back: `kubectl -n default create configmap
   akasha-restore-mark` before this step, `kubectl -n default create configmap akasha-after-mark`
   after it. Step 6 must find the first one only.

2. **The new VM.** Irreversible: the old VM and its disk are destroyed first, then the new one is
   created; if Nova cannot place it, there is no server until a new apply succeeds. Its address and
   floating IP stay; its OpenStack ID and host key change. The host key comes from the console, for both
   addresses:

   ```bash
   cd "$R/infra/opentofu/live/l3-k8s"
   ping -i 0.5 -c 20 -q 10.10.0.1 | tail -2   # no loss, the maximum below 500 ms
   BAO_TOKEN=$L3_TOKEN tofu plan -input=false -replace='openstack_compute_instance_v2.node["k3s-server-1"]' -out=l3.plan   # 1 to add, 0 to change, 1 to destroy
   BAO_TOKEN=$L3_TOKEN tofu show -no-color l3.plan | grep -E '^  # '   # only k3s-server-1, "will be replaced, as requested"
   BAO_TOKEN=$L3_TOKEN tofu apply l3.plan && BAO_TOKEN=$L3_TOKEN tofu plan -input=false \
     && cd "$R" && { ssh-keygen -R 10.20.0.162; ssh-keygen -R 192.168.10.11; }   # No changes.
   V="uv run --isolated --locked --only-group openstack --quiet python $R/infra/scripts/k3s_vms.py"
   $V && $V --known-hosts k3s-server-1 > ~/.ssh/k3s-server-host && [ "$(grep -c . ~/.ssh/k3s-server-host)" = 2 ] \
     && ssh-keygen -lf ~/.ssh/k3s-server-host && cat ~/.ssh/k3s-server-host >> ~/.ssh/known_hosts
   NEW=$(ssh -o LogLevel=error -o BatchMode=yes $S 'cat /var/lib/cloud/data/instance-id'); echo "NEW=$NEW (OLD=$OLD)"
   ```

   "no host key on the console": the first boot is not over; run the `$V` line again a minute later.
   Then the state's copy and restic ([opentofu-l3.md](opentofu-l3.md)).

3. **The old agents' token on it, before K3s.** The remote side refuses anything but 64 characters:

   ```bash
   renew && BAO_TOKEN="$ADMIN" bao kv get -field=token kv/k3s/agent-token | tr -d '\n' \
     | ssh -o LogLevel=error $S 'sudo bash -c "t=\$(cat); [ \${#t} = 64 ] || { echo no token; exit 1; }; umask 077; mkdir -p /etc/rancher/k3s; printf %s \"\$t\" > /etc/rancher/k3s/agent-token; echo agent token written"'
   ```

4. **Its base and K3s, alone; then restic, and the snapshot out of the repository.** The first run
   starts an empty cluster on it for a while: the workers, the link to OpenStack and the checks are
   left out. It also writes that empty cluster's admin into `~/.kube/akasha.yaml`, so `kubectl` fails
   until step 8. The backup timer is stopped at once: it would send the empty cluster's snapshots.

   ```bash
   cp ~/.kube/akasha.yaml ~/.kube/akasha.yaml.before-restore && cd "$R/infra/ansible" \
   && uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --limit k3s-server-1 --skip-tags cloud,verify -e "@$HOME/akasha-private/lab_vms.yml" \
   && uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --limit k3s-server-1 --tags backup -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/backup_k3s.yml" \
   && ssh -o LogLevel=error $S 'sudo systemctl disable --now akasha-k3s-backup.timer; systemctl is-active akasha-k3s-backup.timer' \
   ; ssh -o LogLevel=error $S "sudo bash -c 'set -a; . /etc/akasha/k3s-backup/k3s.env; set +a; restic --no-lock dump $ID /var/lib/rancher/k3s/server/db/snapshots/$N > /root/$N; sha256sum < /root/$N | cut -c1-16'" 2>&1 | mb
   # failed=0 twice; inactive; the SHA-256 of step 1
   ```

   The first run must say `ok`, not `changed`, at "Make the agents' join token, once": it kept the
   token of step 3.

5. **Every node stopped, the empty cluster's data removed, the snapshot restored** with the old server
   token. Two traps: `--token-file` is not enough for a restore (the token goes through `K3S_TOKEN`,
   read from stdin); and a K3s started after a failed restore makes a new, empty cluster without a word,
   so stop here unless the reset's message is there.

   The reset runs only when both workers are stopped and the server's data is gone:

   ```bash
   W=$(for w in 192.168.10.21 192.168.10.22; do ssh -o LogLevel=error -J $S debian@$w 'sudo k3s-killall.sh >/dev/null 2>&1; echo "$(hostname) $(systemctl is-active k3s-agent)"'; done); echo "$W"
   X=$(ssh -o LogLevel=error $S "if [ \"\$(cat /var/lib/cloud/data/instance-id)\" = '$NEW' ]; then sudo systemctl stop k3s; sudo k3s-killall.sh >/dev/null 2>&1; sudo rm -rf /var/lib/rancher/k3s/server && echo 'empty cluster removed'; else echo 'NOT the new VM: stop'; fi"); echo "$X"
   [ "$(grep -c ' inactive$' <<< "$W")" = 2 ] && [ "$X" = "empty cluster removed" ] \
   && renew && BAO_TOKEN="$ADMIN" bao kv get -field=token kv/k3s/server-token | tr -d '\n' \
     | ssh -o LogLevel=error $S "sudo bash -c 'K3S_TOKEN=\$(cat); [ \${#K3S_TOKEN} -gt 64 ] || { echo \"no token\"; exit 1; }; export K3S_TOKEN; k3s server --cluster-reset --cluster-reset-restore-path=/root/$N > /root/reset.log 2>&1'; sudo grep -c 'membership has been reset' /root/reset.log"
   # both workers inactive; empty cluster removed; token ok; 1
   ```

   If the link drops during the reset: `ssh $S 'pgrep -af cluster-reset; sudo tail -3 /root/reset.log'`.
   Wait while it runs. When it has stopped without the message: `sudo rm -rf /var/lib/rancher/k3s/server`
   on the server, then the last command again (`/root/$N` stays).

6. **The server started, twice, and the data checked.** The second start proves that the agents' token
   matches the snapshot (with another one: `cred/passwd newer than datastore`, at every start):

   ```bash
   ssh -o LogLevel=error $S 'sudo bash -s' <<'EOF'
   t=$(date '+%F %T'); systemctl start k3s; sleep 20; systemctl restart k3s; sleep 20
   echo "$(systemctl is-active k3s) restarts=$(systemctl show k3s -p NRestarts --value) newer=$(journalctl -u k3s --since "$t" --no-pager -o cat | grep -c 'newer than datastore')"   # active restarts=0 newer=0
   k3s kubectl get nodes --no-headers | awk '{print $1}'                 # the three old nodes
   k3s kubectl -n kube-system get secret cloud-config -o name           # a Secret decrypts
   k3s secrets-encrypt status | head -2
   k3s kubectl get configmap -A --no-headers | awk '$2 ~ /^akasha-.*-mark$/ {print $1, $2}'   # a drill: akasha-restore-mark only
   EOF
   ```

7. **The node with the old OpenStack ID.** The snapshot holds `k3s-server-1` with the old VM's ID, which
   Kubernetes cannot change and the cloud provider no longer finds. A plain `kubectl delete node` hangs:
   K3s then tries to remove the only member of etcd, and refuses. The node goes without its finalizers,
   with the old machine's node password, and the server registers again. K3s restarts by itself when
   its node goes, so the Secret's line may answer "connection reset": harmless, the check at the end
   counts the password failures:

   ```bash
   ssh -o LogLevel=error $S 'sudo bash -s' <<'EOF'
   K="k3s kubectl"
   echo "old: $($K get node k3s-server-1 -o jsonpath='{.spec.providerID}')"
   $K delete node k3s-server-1 --wait=false
   $K patch node k3s-server-1 --type=merge -p '{"metadata":{"finalizers":null}}'
   $K -n kube-system delete secret k3s-server-1.node-password.k3s --ignore-not-found
   systemctl restart k3s
   for i in $(seq 1 30); do id=$($K get node k3s-server-1 -o jsonpath='{.spec.providerID}' 2>/dev/null); [ -n "$id" ] && break; sleep 5; done
   echo "new: $id (instance $(cat /var/lib/cloud/data/instance-id))"   # the same ID
   echo "etcd: $($K get --raw /healthz/etcd)"
   $K get events -A --field-selector reason=NodePasswordValidationFailed --no-headers | wc -l   # 0
   EOF
   ```

8. **The whole playbook** ([Install, or apply a change](#install-or-apply-a-change)): the workers start
   again with their token, unchanged; the server's label and the laptop's kubeconfig come back. Its
   checks must pass; a second run must keep K3s' start times ([Upgrade K3s](#upgrade-k3s), step 4).
   Run it without `| tail`: tail prints only at the end, and some tasks wait a minute or two for
   pods. The playbook stopping with the server `UNREACHABLE`: see whether its compute restarted
   ([openstack-deploy.md](openstack-deploy.md), "Failure modes").

9. **The backup again on the new server:** the role again (`--tags backup`, it enables the timer),
   then a snapshot and the first run, then the files of the restore removed. The job needs a snapshot
   younger than 13 hours on the disk, or it fails and pings `/fail`; K3s takes its first one at the
   next 00:00 or 12:00 UTC:

   ```bash
   cd "$R/infra/ansible" \
   && uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --limit k3s-server-1 --tags backup -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/backup_k3s.yml" 2>&1 | tail -n 4 \
   && ssh -o LogLevel=error $S 'sudo k3s etcd-snapshot save 2>&1 | tail -n 1; sudo systemctl start akasha-k3s-backup
     echo "$(systemctl show akasha-k3s-backup -p Result) timer=$(systemctl is-active akasha-k3s-backup.timer)"' 2>&1 | mb   # Result=success timer=active
   ssh -o LogLevel=error $S "sudo rm -f /root/$N /root/reset.log"
   kubectl -n default delete configmap akasha-restore-mark   # a drill's mark
   rm ~/.kube/akasha.yaml.before-restore
   ```

   The snapshot of step 1 stays in the repository; the new server has no copy of it.

### The server is already lost

No step 1. After step 4's two role runs (the role's last check fails if the repository's newest copy
is older than 26 hours: expected here, the rest is installed), on the new server choose the newest
snapshot taken before the loss, never one made after the new VM booted:

```bash
ssh -o LogLevel=error $S "sudo bash -c 'set -a; . /etc/akasha/k3s-backup/k3s.env; set +a; restic snapshots --host k3s-server-1 --compact; restic ls latest /var/lib/rancher/k3s/server/db/snapshots'" 2>&1 | mb
```

`ID` is the snapshot's ID, `N` the newest file in it; then step 4's last command and the rest. The
tokens are the ones in OpenBao.

## The pods' network between the nodes

Before CoreDNS runs, by address. The pods tolerate every taint, so each node gets one:

```bash
kubectl apply -f - <<'EOF'
apiVersion: apps/v1
kind: DaemonSet
metadata: {name: akasha-net, namespace: default}
spec:
  selector: {matchLabels: {app: akasha-net}}
  template:
    metadata: {labels: {app: akasha-net}}
    spec:
      tolerations: [{operator: Exists}]
      automountServiceAccountToken: false
      securityContext: {runAsNonRoot: true, runAsUser: 65534, seccompProfile: {type: RuntimeDefault}}
      containers:
        - name: web
          image: busybox@sha256:5b0da975d434fb4475a57a353c505122dffbe8b066b7414a3a4391e20bc41028  # 1.37
          command: [sh, -c, "mkdir -p /tmp/w && hostname > /tmp/w/index.html && exec httpd -f -p 8080 -h /tmp/w"]
          securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
EOF
kubectl rollout status ds/akasha-net --timeout=120s
for p in $(kubectl get pods -l app=akasha-net -o name); do for ip in $(kubectl get pods -l app=akasha-net -o jsonpath='{.items[*].status.podIP}'); do
  echo "$p -> $ip: $(kubectl exec $p -- wget -qO- -T 4 http://$ip:8080/ 2>&1)"; done; done   # nine answers
kubectl delete ds/akasha-net
```

## Upgrade K3s

Once the release is 6 days old: change the version and the two SHA-256 in the role's defaults (the
binary's from the release's `sha256sum-amd64.txt`, the script's from `install.sh` at the same tag),
then run the playbook: it restarts the server, then the workers. One minor version at a time.

1. A snapshot sent off-site first: runbook [backups.md](backups.md), "Before a risky change". It is
   the way back (K3s' [roll-back](https://docs.k3s.io/upgrades/roll-back) restores a snapshot of the
   old version).
2. `--check --tags k3s`: the binary changes on every node.
3. `--tags k3s`: the API is away for about 12 s (v1.37.4, 2026-12-22); pods keep running.
4. A second run must keep K3s' start times (`systemctl show k3s -p ExecMainStartTimestamp`, and
   `k3s-agent` on the workers). It still shows changes: the collection always runs the install script.
5. Some days later, delete the snapshot of step 1: `sudo k3s etcd-snapshot delete <name>`.

A node that rebooted reports a change on IPv6 forwarding: harmless (ADR-0075 Updates).

## Remove K3s

Destroys the cluster and everything in etcd. On the workers first, then the server:
`sudo k3s-agent-uninstall.sh`, `sudo k3s-uninstall.sh`. Replacing the VMs
([opentofu-l3.md](opentofu-l3.md)) does the same from a clean system.
