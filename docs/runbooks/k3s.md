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
  `Multi-Attach error`: the volume is still on the node the pod left; on a node that died, Kubernetes
  waits 6 minutes.

## Load balancers

A Service of type `LoadBalancer` gets a load balancer of OVN and a floating IP; both go away with it.
Connections go to a port between 30000 and 32767 (NodePort) of the workers, never of the server. The
project's quota: 3 load balancers, 4 floating IPs, one of them the server's.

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

## The server's token in OpenBao (once, after the install)

Without it, a snapshot of etcd cannot be restored: it encrypts the cluster's keys. In an OpenBao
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
