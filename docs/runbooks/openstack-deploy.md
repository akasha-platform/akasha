# OpenStack: deploy and smoke test

Design:
* [ADR-0054](../adr/0054-first-openstack-deployment.md): services, memory tuning, tenant MTU,
  Docker and images, credentials, smoke test;
* [ADR-0055](../adr/0055-measured-memory-of-the-openstack-nodes.md): Nova's reserved memory,
  measured;
* [ADR-0056](../adr/0056-kolla-prometheus-in-the-lab.md): Kolla's Prometheus, its checks and
  cAdvisor's flags;
* [ADR-0057](../adr/0057-octavia-with-the-ovn-provider.md): Octavia with the OVN provider and its
  test;
* [ADR-0053](../adr/0053-openstack-api-tls-and-vips.md): the VIPs and TLS;
* [ADR-0052](../adr/0052-kolla-passwords-in-openbao.md): passwords on the bastion's tmpfs;
* [ADR-0006](../adr/0006-openstack-topology-v1b.md): 1 controller, 2 computes, 3 OVN gateway
  chassis, distributed floating IPs.

Kolla-Ansible's configuration is `infra/kolla` (`globals.yml`, `globals.d/`, `config/`,
`multinode`). Every `kolla-ansible` command runs on the bastion, as `akasha`, from
`~/akasha/infra/kolla`, during a Kolla session:

* **Never run these:**
  * `kolla-ansible post-deploy`: it writes the admin's password to the disk. `read` writes the
    admin's `clouds.yaml` to the tmpfs instead;
  * `kolla-ansible certificates`;
  * `kolla-ansible destroy`, except as an explicit, confirmed step;
  * any `kolla-ansible` command with `--diff`.
* **Nodes:** the commands reach them as `debian` with an 8-hour certificate (runbook
  `bastion.md`).

## A Kolla session

From the laptop, at the repository's root (OpenBao unsealed):

```bash
pw() { mise exec -- uv run --locked --quiet python infra/opentofu/scripts/tofu_passphrase.py --service akasha-openbao --plain operator; }
pw | ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 'sudo -iu akasha akasha-ssh-cert'
pw | ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.10 'sudo -iu akasha akasha-kolla-passwords read'
unset -f pw
ssh debian@10.10.0.10
```

On the bastion, `sudo -iu akasha` alone, then the rest once its prompt shows (lines pasted
with it may run in the wrong shell):

```bash
sudo -iu akasha
```

```bash
cd ~/akasha/infra/kolla
# </dev/null: otherwise kolla-ansible reads, and loses, the lines pasted after it.
K() { mise exec -- uv run --locked kolla-ansible "$@" --configdir . -i multinode </dev/null; }
O() { OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal \
        mise exec -- uv run --locked openstack "$@"; }
# … the step's commands …
akasha-kolla-passwords clean          # at the end; the timer removes a forgotten copy after 8 hours
```

A session holds every password of the cloud, the APIs' private key and the admin's
`clouds.yaml` on the bastion. It is opened for a task and closed right after: the running
cloud does not need it, since each node keeps its own configuration in `/etc/kolla`.

Kolla-Ansible is the tool of the cloud's whole life, not of its installation only. A session
is needed for:
* every `kolla-ansible` command: a changed setting (`reconfigure`), a new service (`deploy`),
  an upgrade, `mariadb-recovery` or `mariadb-backup`;
* the yearly renewal of the APIs' certificate (`reconfigure -t loadbalancer`, ADR-0053);
* a change of a Kolla password (Kolla's password rotation, ADR-0052);
* an `openstack` command as the admin from the bastion.

The resources inside OpenStack (projects, users, networks, images, flavors) are OpenTofu's
from P3 on, with their own credentials.

When a script reaches the bastion on stdin (`ssh … 'sudo -iu akasha bash -s' <<'EOF'`), an
`ssh` inside it must have `-n`. Without it, that `ssh` reads the rest of the script, and bash
ends early without an error.

## 1. Prepare the nodes (once)

From the laptop, in `infra/ansible`. The role `os_node_prep`, on the three nodes:
* disables cloud-init after the first boot (`/etc/cloud/cloud-init.disabled`): the nodes'
  user-data has `manage_etc_hosts: true`, which would put back `127.0.1.1 <name>` in
  `/etc/hosts` at every boot and break RabbitMQ;
* pins Docker's packages that Kolla does not pin, blocks `docker-buildx-plugin` and
  `docker-compose-plugin`, and checks the installed versions once Docker is there;
* on the computes, adds `no-kvmapf` to the kernel's arguments, active after a reboot (section 9);
* on `os-ctl01`, creates Cinder's volume group `cinder-volumes` on the blank disk
  `/dev/disk/by-id/virtio-lv_cinder`. It refuses any disk that is not `lv_cinder` (serial),
  blank, or already that volume group.

```bash
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep --check --diff -e "@$HOME/akasha-private/lab_vms.yml"
# the dry run already stops on os-ctl01: "… is blank. Creating the volume group … run again with
# -e os_node_prep_cinder_confirm=true"; nothing was written
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e "@$HOME/akasha-private/lab_vms.yml" \
  -e os_node_prep_cinder_confirm=true                               # writes to the whole disk
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e "@$HOME/akasha-private/lab_vms.yml"   # changed=0
ssh -o LogLevel=error debian@10.10.0.11 'sudo vgs cinder-volumes; sudo pvs'
```

* **A half-made volume group** (`pvcreate` done, `vgcreate` failed): the role refuses
  (`fstype=LVM2_member`, `pv_vg=` empty). On `os-ctl01`, only if `sudo vgs` shows no
  `cinder-volumes`: `sudo pvremove /dev/disk/by-id/virtio-lv_cinder`, then run the role again.

## 2. Bootstrap the nodes

In a Kolla session: `K bootstrap-servers`. On Debian, Kolla writes its block in `/etc/hosts`
(and a cloud-init setting that the user-data overrides, hence the step above), installs Docker
CE from Docker's repository, Docker's Python SDK and `kolla.target`, and
removes `open-iscsi` (iscsid runs in a container). Then, from the laptop, in `infra/ansible`,
the role checks the versions apt installed:

```bash
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e "@$HOME/akasha-private/lab_vms.yml"   # changed=0, no failure
```

Kolla works as `debian` (`ansible_user`): it creates no user `kolla` (`create_kolla_user` is
false). And, from the laptop:

```bash
for n in 10.10.0.11 10.10.0.21 10.10.0.22; do ssh -o BatchMode=yes -o LogLevel=error debian@$n '
  echo "== $(hostname)"; getent ahostsv4 $(hostname) | awk "{print \$1}" | sort -u
  grep -c "^127\.0\.1\.1" /etc/hosts; sudo docker version --format "{{.Server.Version}}"
  sudo cat /etc/docker/daemon.json | tr -d "\n "; echo
  gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc 2>/dev/null | awk -F: "/^fpr/{print \$10; exit}"'; done
# the node's own 10.10.0.x address only, as RabbitMQ's precheck asks (getent ahostsv4: getent
# hosts also lists IPv6 link-local addresses); 0; 29.10.0;
# "bridge":"none","ip-forward":false,"iptables":false; 9DC858229FC7DD38854AE2D88D81803C0EBFCD88
```

**Reboot one node at a time** (`os-cmp02`, then `os-cmp01`, then `os-ctl01`), from the laptop.
`systemctl reboot` returns at once and SSH still answers for a moment: wait for a new
`boot_id`, never only for SSH. cloud-init no longer runs; the network it wrote at the first
boot stays (checked on 2026-11-28).

```bash
check() { ssh -o BatchMode=yes -o LogLevel=error debian@$1 '
  echo "== $(hostname) booted $(uptime -s)"; cloud-init status 2>/dev/null | head -n 1
  grep -c "^127\.0\.1\.1" /etc/hosts; getent ahostsv4 $(hostname) | awk "{print \$1}" | sort -u
  ip -br addr show mgmt; ip -br addr show tun; ip -br link show ext
  ip -o link show tun | grep -o "mtu [0-9]*"
  ip -4 route show default; resolvectl dns mgmt | awk "{print \$NF}"
  getent hosts router.akasha.internal; chronyc -n tracking | grep -E "^Reference|^Leap"
  systemctl is-active docker'; }
rb() { local n=$1 old new
  old=$(ssh -o BatchMode=yes -o LogLevel=error debian@$n cat /proc/sys/kernel/random/boot_id)
  ssh -o BatchMode=yes -o LogLevel=error debian@$n 'sudo systemctl reboot' || true
  until new=$(ssh -o BatchMode=yes -o ConnectTimeout=3 -o LogLevel=error debian@$n cat /proc/sys/kernel/random/boot_id 2>/dev/null) \
        && [ -n "$new" ] && [ "$new" != "$old" ]; do sleep 5; done
  echo "rebooted: $old -> $new"; check $n; }
rb 10.10.0.22      # then 10.10.0.21, then 10.10.0.11 (and: sudo vgs cinder-volumes)
# status: disabled; 0; the node's address; mgmt and tun with their addresses, ext up without
# one; mtu 9000; default via 10.10.0.1; DNS 10.10.0.1; chrony Normal; docker active
```

If a node does not come back: its serial console from `insa` (runbook `lab-vms.md`), then
`sudo rm /etc/cloud/cloud-init.disabled && sudo reboot`.

## 3. Pull the images and run the prechecks

```bash
K pull
K prechecks --limit baremetal --use-test-images
```

And the digests, from the laptop:

```bash
for n in 10.10.0.11 10.10.0.21 10.10.0.22; do ssh -o BatchMode=yes -o LogLevel=error debian@$n \
  'sudo docker image ls --digests --format "{{.Repository}}:{{.Tag}} {{.Digest}}"' | sort; done
```

* **Digests:** record them in ADR-0054's Implementation. A later `pull` is a change of its
  own: it brings the images rebuilt since under the same tag.
* **A service added later** (ADR-0056): pull its tag only, `K pull -t prometheus`, never a full
  `pull`. Compare the digests before and after; only the new service's images may appear:

  ```bash
  imgs() { for n in 11 21 22; do ssh -n -o BatchMode=yes -o LogLevel=error debian@10.10.0.$n \
    'sudo docker image ls --digests --format "{{.Repository}}:{{.Tag}} {{.Digest}}"' | sed "s/^/10.10.0.$n /"; done | LC_ALL=C sort; }
  imgs > /tmp/images-before.txt          # before the pull; after it: imgs > /tmp/images-after.txt
  LC_ALL=C comm -23 /tmp/images-before.txt /tmp/images-after.txt   # removed or changed: nothing
  LC_ALL=C comm -13 /tmp/images-before.txt /tmp/images-after.txt   # added: the new service's images
  ```
* **`--use-test-images`:** Kolla's `quay.io` images are test images. The owner chose to use
  them for now (ADR-0054 Updates, open question B17).
* **`--limit baremetal`:** the precheck "passwordless sudo" would fail on `localhost`.
  `akasha` has no sudo (ADR-0040), and a deployment does not need it on the bastion.

## 4. Deploy

The log can hold secrets, so it stays on the tmpfs, which `clean` empties:

```bash
K deploy > /run/akasha-kolla/deploy.log 2>&1; echo "deploy exit=$?"
grep -E "^(localhost|os-c)[^ ]* +: ok=" /run/akasha-kolla/deploy.log   # the recap
grep -A2 "^fatal:" /run/akasha-kolla/deploy.log                       # each followed by "...ignoring" if ignored
```

It takes about 16 minutes. A failed `deploy` can be run again: it continues where the state
is.

The recap must show `failed=0`. One `fatal` is expected on a first deployment, counted as
`ignored=1` on `os-ctl01`: "Check MariaDB service port liveness" finds no MariaDB yet, and
Kolla then bootstraps a new cluster (ADR-0054 Implementation).

Then, in the same session:

```bash
O endpoint list -c "Service Name" -c Interface -c URL --sort-column "Service Name"   # internal https://api-int…, public https://api… (no admin endpoints)
O compute service list; O network agent list; O volume service list               # all up
# ProxySQL, from os-ctl01 itself: the nodes' firewall drops 3306 from the bastion (ADR-0065).
# The lab's root there is Kolla's copy (kolla_copy_ca_into_containers).
ssh -n debian@10.10.0.11 '(exec 3<>/dev/tcp/10.10.0.101/3306) 2>/dev/null && echo "3306 OPEN on .101 (wrong)" || echo "3306 closed on .101"
  sudo openssl s_client -starttls mysql -connect api-int.akasha.internal:3306 -verify_return_error \
    -CAfile /etc/kolla/proxysql/ca-certificates/akasha-root-ca.crt </dev/null 2>/dev/null | grep -E "^subject=|Verify return code"'
```

From the laptop, which does not trust the lab's root (ADR-0047) and does not use the lab's DNS:
`--resolve` gives curl the name's address.

```bash
for p in api-int=10.10.0.100 api=10.10.0.101; do n=${p%%=*}.akasha.internal
  echo "$n: $(curl -sS --resolve $n:5000:${p#*=} --cacert infra/pki/akasha-root-ca.crt https://$n:5000/v3 | jq -r .version.id)"
done
curl -sS --resolve api.akasha.internal:5000:10.10.0.101 https://api.akasha.internal:5000/v3 2>&1 | head -n 1   # fails: error 60, unknown CA
```

Containers and memory on each node, from the laptop:

```bash
for n in 11 21 22; do ssh -o BatchMode=yes -o LogLevel=error debian@10.10.0.$n 'hostname
  sudo docker ps -a --filter health=unhealthy --filter status=restarting --format "{{.Names}} {{.Status}}"
  sudo docker ps -a --filter status=exited --format "{{.Names}} {{.Status}}"; free -m | sed -n 2p'; done   # nothing listed
```

The exporters (ADR-0056) are scraped from the home node (ADR-0059): check their targets there
(runbook `home-monitoring.md`, "Use"). Kolla's own Prometheus server and Alertmanager are off.

The OpenStack exporter scrapes every 5 minutes: its target may be `unknown` until then.

Octavia (ADR-0057), with `python-octaviaclient` from the group `openstack`:

```bash
O loadbalancer provider list -f value                                   # ovn OVN provider, and nothing else
O endpoint list --service octavia -f value -c Interface -c URL | sort    # internal https://api-int…:9876, public https://api…:9876
```

## 5. Smoke test

In a Kolla session on the bastion, with the admin's project cloud (`O`). Everything is created
with the prefix `smoke-` and deleted at the end. Two choices of the owner (ADR-0054
Implementation): the instances get an SSH key made for the test on the tmpfs, not CirrOS's
published password, and only the bastion may reach them (SSH and ping), besides ping between
the instances. The key also proves the metadata service: the instance can get it only from
there.

The image, checked against its SHA-256, and the resources:

```bash
img=~/cirros-0.6.3-x86_64-disk.img
curl -sSfL -o $img https://download.cirros-cloud.net/0.6.3/cirros-0.6.3-x86_64-disk.img   # redirects to GitHub
echo "7d6355852aeb6dbcd191bcda7cd74f1536cfe5cbf8a10495a7283a8396e4b75b  $img" | sha256sum -c
O network create --external --provider-network-type flat --provider-physical-network physnet1 smoke-ext
O subnet create --network smoke-ext --subnet-range 10.20.0.0/24 --gateway 10.20.0.1 --no-dhcp \
  --allocation-pool start=10.20.0.100,end=10.20.0.250 smoke-ext-subnet
O network create smoke-net
O subnet create --network smoke-net --subnet-range 192.168.100.0/24 --dns-nameserver 10.20.0.1 smoke-subnet
O network show smoke-ext -c mtu -f value; O network show smoke-net -c mtu -f value               # 1500, 1500
O router create smoke-router
O router set --external-gateway smoke-ext smoke-router
O router add subnet smoke-router smoke-subnet
O image create --disk-format qcow2 --container-format bare --file $img smoke-cirros
O flavor create --vcpus 1 --ram 256 --disk 1 smoke-tiny
O security group create smoke-sg
O security group rule create --protocol icmp --remote-ip 10.10.0.10/32 smoke-sg
O security group rule create --protocol icmp --remote-group smoke-sg smoke-sg
O security group rule create --protocol tcp --dst-port 22 --remote-ip 10.10.0.10/32 smoke-sg
O security group rule create --protocol tcp --dst-port 22 --remote-ip 192.168.100.0/24 smoke-sg   # OVN's health checks (load balancer)
k=/run/akasha-kolla/smoke_ed25519; kh=/run/akasha-kolla/smoke_known_hosts
ssh-keygen -q -t ed25519 -N '' -C smoke -f $k
O keypair create --public-key $k.pub smoke-key
declare -A F
for c in os-cmp01 os-cmp02; do
  O server create --flavor smoke-tiny --image smoke-cirros --network smoke-net --security-group smoke-sg \
    --key-name smoke-key --availability-zone nova:$c --wait smoke-$c
  F[$c]=$(O floating ip create smoke-ext -f value -c floating_ip_address)
  O server add floating ip smoke-$c "${F[$c]}"
done
O server list --long -c Name -c Status -c Host -c Networks          # ACTIVE, one on each compute
```

The checks. `S` logs in to an instance; `-n` keeps it from reading stdin (runbook's "A Kolla
session"):

```bash
S() { local ip=$1; shift; ssh -n -i $k -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
        -o HashKnownHosts=no -o UserKnownHostsFile=$kh -o ConnectTimeout=5 cirros@$ip "$@"; }
for c in os-cmp01 os-cmp02; do       # the instance boots for a while after ACTIVE
  for i in $(seq 36); do S ${F[$c]} true 2>/dev/null && break; sleep 5; done
  S ${F[$c]} 'ip link show eth0 | grep -o "mtu [0-9]*"'            # mtu 1500 (from OVN's DHCP)
  ping -c 3 ${F[$c]}                                               # the router lets br-mgmt reach br-ext (ADR-0037)
  ping -c 3 -M do -s 1472 ${F[$c]}                                 # 1500 bytes through br-ext, not through tun
done
ip2=$(O port list --server smoke-os-cmp02 -f value -c "Fixed IP Addresses" | grep -o "192\.168\.100\.[0-9]*")
S ${F[os-cmp01]} "ping -c 3 -s 1472 $ip2"                          # 1500-byte packets across tun (Geneve)
ssh -n debian@10.10.0.11 'sudo docker exec ovn_nb_db ovn-nbctl --no-leader-only --columns=cidr,options list DHCP_Options' \
  | grep -o 'ntp_server="[^"]*"'                                   # ntp_server="10.20.0.1" (ADR-0036)
```

A volume, on one instance:

```bash
O volume create --size 1 smoke-vol
until [ "$(O volume show smoke-vol -c status -f value)" = available ]; do sleep 2; done
O server add volume smoke-os-cmp01 smoke-vol
until [ "$(O volume show smoke-vol -c status -f value)" = in-use ]; do sleep 2; done
S ${F[os-cmp01]} 'grep -E " vd[a-z]$" /proc/partitions'             # vda and vdb, 1048576 blocks
```

A load balancer with the OVN provider (ADR-0057), SSH on port 22 to both instances. Both
instances' host keys, recorded through their own floating IPs, are copied under the load
balancer's address, so that every connection through it is still checked:

```bash
O loadbalancer create --name smoke-lb --provider ovn --vip-subnet-id smoke-subnet --wait >/dev/null
O loadbalancer listener create --name smoke-l22 --protocol TCP --protocol-port 22 --wait smoke-lb >/dev/null
O loadbalancer pool create --name smoke-pool --listener smoke-l22 --protocol TCP --lb-algorithm SOURCE_IP_PORT --wait >/dev/null
for c in os-cmp01 os-cmp02; do
  ip=$(O port list --server smoke-$c -f value -c "Fixed IP Addresses" | grep -o "192\.168\.100\.[0-9]*")
  O loadbalancer member create --name smoke-$c --subnet-id smoke-subnet --address $ip --protocol-port 22 --wait smoke-pool >/dev/null
done
O loadbalancer healthmonitor create --name smoke-hm --type TCP --delay 5 --timeout 3 --max-retries 2 --wait smoke-pool >/dev/null
O loadbalancer show smoke-lb -f value -c provider -c provisioning_status -c operating_status   # ovn ACTIVE ONLINE
L=$(O floating ip create smoke-ext --port "$(O loadbalancer show smoke-lb -f value -c vip_port_id)" -f value -c floating_ip_address)
awk -v l=$L -v a=${F[os-cmp01]} -v b=${F[os-cmp02]} '$1==a || $1==b {$1=l; print}' $kh > $kh.lb; cat $kh.lb >> $kh; rm -f $kh.lb
sleep 20; O loadbalancer member list smoke-pool -f value -c name -c operating_status          # both ONLINE
for i in $(seq 12); do S $L hostname; done | sort | uniq -c                                   # both instances
O server stop smoke-os-cmp02; sleep 40
O loadbalancer member list smoke-pool -f value -c name -c operating_status                    # smoke-os-cmp02 ERROR
for i in $(seq 6); do S $L hostname; done | sort | uniq -c                                    # 6 smoke-os-cmp01
```

`SOURCE_IP_PORT` spreads connections by their source port: 12 connections reach both
instances unless chance says otherwise (8 and 4 at step 7c). The health checks come from a
port of OVN's in the subnet, hence the security group's rule for `192.168.100.0/24`.

Delete everything, in this order; the commands can be run again:

```bash
O loadbalancer delete --cascade --wait smoke-lb
O server remove volume smoke-os-cmp01 smoke-vol
for i in $(seq 60); do s=$(O volume show smoke-vol -c status -f value 2>/dev/null); case $s in detaching|in-use) sleep 2;; *) break;; esac; done
O volume delete smoke-vol
for c in os-cmp01 os-cmp02; do O server delete --wait smoke-$c; done
for f in $(O floating ip list --network smoke-ext -f value -c ID); do O floating ip delete "$f"; done
O router remove subnet smoke-router smoke-subnet; O router unset --external-gateway smoke-router
O router delete smoke-router; O subnet delete smoke-subnet; O network delete smoke-net
O subnet delete smoke-ext-subnet; O network delete smoke-ext
O security group delete smoke-sg; O flavor delete smoke-tiny; O image delete smoke-cirros; O keypair delete smoke-key
rm -f $img $k $k.pub $kh
{ O server list -f value -c Name; O volume list -f value -c Name; O network list -f value -c Name
  O router list -f value -c Name; O security group list -f value -c Name; O flavor list --all -f value -c Name
  O image list -f value -c Name; O keypair list -f value -c Name; O loadbalancer list -f value -c name; } | grep -c '^smoke-'   # 0
O floating ip list -f value -c ID | wc -l                                                    # 0
```

The volume group keeps one LV, Cinder's thin pool, at 0 % data:

```bash
ssh -o BatchMode=yes debian@10.10.0.11 'sudo lvs -o lv_name,lv_attr,lv_size,data_percent cinder-volumes'   # cinder-volumes-pool twi-aotz-- 114.00g 0.00
```

## 6. Change a setting

For a changed file of `infra/kolla` on `main`, such as `config/nova/nova-compute.conf`
(ADR-0055). Kolla-Ansible runs from the bastion's clone, so update it first (runbook
`bastion.md`, "Update the code"), then open a Kolla session.

`reconfigure` writes the configuration again and restarts only the containers whose files
changed. `-t` limits it to the roles concerned, with the tags of Kolla-Ansible's playbooks
(`site.yml`, `nova.yml`): `nova-cell` for `nova-compute`, `neutron`, `loadbalancer` for HAProxy.

```bash
K reconfigure -t nova-cell,neutron > /run/akasha-kolla/reconfigure.log 2>&1; echo "reconfigure exit=$?"
grep -E "^(localhost|os-c)[^ ]* +: ok=" /run/akasha-kolla/reconfigure.log                      # failed=0
grep -A2 "^fatal:" /run/akasha-kolla/reconfigure.log                                          # nothing
grep "^RUNNING HANDLER" /run/akasha-kolla/reconfigure.log | sed 's/ \*.*//' | sort | uniq -c   # what restarted
awk '/^TASK \[/{t=$0} /^changed:/{print substr(t, 1, 110)}' /run/akasha-kolla/reconfigure.log | uniq   # what changed
```

Read the log before `clean`, which removes it with the tmpfs's other files.

The handlers that ran name the containers that restarted: only the services of the changed
file. Then check the setting in the file Kolla rendered on the node (`/etc/kolla/<service>/`):

```bash
ssh debian@10.10.0.21 'sudo grep -H reserved_host_memory_mb /etc/kolla/nova-compute/nova.conf'   # 2304
```

For Nova's reserved memory, Placement shows what the scheduler uses, about a minute after
`nova-compute` restarted:

```bash
OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml mise exec -- uv run --locked python - <<'PY'
import openstack
c = openstack.connect(cloud="kolla-admin-internal")
for rp in c.placement.resource_providers():
    for inv in c.placement.resource_provider_inventories(rp):
        if inv.resource_class == "MEMORY_MB":
            print(rp.name, "MEMORY_MB total", inv.total, "reserved", inv.reserved, "ratio", inv.allocation_ratio)
PY
# os-cmp01 MEMORY_MB total 7543 reserved 2304 ratio 1.0, and the same for os-cmp02
```

For Cinder's over-subscription ratio (`config/cinder/cinder-volume.conf`, ADR-0066), the tag
is `cinder` and the file only reaches `cinder-volume` on `os-ctl01`. The scheduler sees the
pool's new ratio after the volume service's next report (about a minute):

```bash
ssh debian@10.10.0.11 'sudo grep -H max_over_subscription_ratio /etc/kolla/cinder-volume/cinder.conf'   # 1.0
O volume backend pool list --long -f json      # the pool's ratio 1.0 (and its thin provisioning)
O volume service list -f value -c Binary -c Host -c State                 # cinder-volume … up
```

If the change touches instances, run the smoke test (section 5), then `clean`.

* **Memory measured after a change:** a restarted container is smaller until the cloud has
  worked again. Compare after an instance has booted, not right after the restart (ADR-0055
  Updates).
* **Going back:** revert the commit on `main`, update the bastion's clone, and run
  `reconfigure` with the same tags. A file removed from `config/` falls back to Kolla's value.

## 7. Horizon

Horizon (step 8d, ADR-0061) answers on both VIPs over TLS: `https://10.10.0.101` from the
laptop, through the tailnet; HTTP redirects to HTTPS. One uWSGI process on `os-ctl01`, sessions in
memcached.

* **The browser trusts the lab's root**, imported once as a website authority:
  `infra/pki/akasha-root-ca.crt`, after checking its SHA-256 fingerprint
  (`openssl x509 -in infra/pki/akasha-root-ca.crt -noout -fingerprint -sha256`, ADR-0047
  Updates). The root's name constraints bound what it can vouch for. A browser that was told to
  ignore the certificate warning before the import shows "Not secure" until it restarts.
* **Login**: the domain `Default`, the user `admin`. Its password is `keystone_admin_password`
  of a Kolla session, shown in the owner's terminal only and cleared right after:

  ```bash
  grep '^keystone_admin_password:' passwords.yml | cut -d' ' -f2
  clear
  ```

  The session is not needed once logged in. Day-to-day users other than `admin` come with P3.
* **What it shows**: no image, flavor or network until P3 creates them with OpenTofu; the smoke
  test deletes its own. Each hypervisor shows about 2.2 GB of RAM used with no instance: that is
  `reserved_host_memory_mb` (2304, ADR-0055), which Nova counts as used.
* **Memory**: after a day of use the `horizon` container held about 380 MiB (184 MiB right
  after the deploy) and `os-ctl01` kept about 1.5 GiB available (ADR-0061 Updates).
* **Turning it off**: `enable_horizon: false` does not remove anything. Remove the container,
  its systemd unit, `/etc/kolla/haproxy/services.d/horizon.cfg` and
  `/etc/kolla/proxysql/{users,rules}/horizon.yaml` by hand, then restart HAProxy and ProxySQL.

## 8. Host firewall

The nodes' firewall (ADR-0065), role `os_node_firewall` (tag `firewall`), loaded commit
confirmed by `nft_commit` in its table scope: only `table inet akasha` is replaced, Docker's
tables stay. The three nodes accept everything from one another (management addresses, Geneve on
`tun`); the bastion and the tailnet get SSH and the API ports on the VIPs; the runner gets the six
APIs' ports on the public VIP only (ADR-0071); the home node's
Prometheus gets each node's exporters; the rest is dropped, a few lines per minute logged as
`akasha drop input:`. ProxySQL (3306) no longer answers the bastion: section 4 checks it from
`os-ctl01`.

**One node at a time, the computes first**, never without `--limit`: a run of
`openstack-nodes.yml` without tags reaches all three nodes in parallel. Before the first node:
`infra/scripts/lab-health.sh` passes apart from the firewall lines, and the serial console of
each node works (runbook `lab-vms.md`), the last way in if SSH is lost.

```bash
cd infra/ansible
n=os-cmp02   # then os-cmp01, then os-ctl01
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags firewall --limit $n --check --diff -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags firewall --limit $n -e "@$HOME/akasha-private/lab_vms.yml"   # again: changed=0
cd ../..
infra/scripts/lab-health.sh   # "<node>: firewall: active/drop" for the nodes done so far
```

The run confirms the rules once Ansible reconnects over SSH; otherwise a timer restores the
previous ones after 180 seconds. That proves SSH only: after each node, check what SSH does not
use, in a Kolla session on the bastion:

```bash
O compute service list -c Binary -c Host -c State -f value; O network agent list -c "Agent Type" -c Host -c Alive -f value
O volume service list -c Binary -c Host -c State -f value          # all up / True
for ip in 10.10.0.11 10.10.0.21 10.10.0.22; do ssh -n debian@$ip 'echo "$(hostname): $(sudo journalctl -k --since -15min --no-pager | grep -c "akasha drop input")"; sudo journalctl -k --since -15min --no-pager | grep "akasha drop input" | grep -o "SRC=[0-9.]* DST=[0-9.]*.*DPT=[0-9]*" | sed "s/ LEN.*PROTO=/ /; s/ SPT=[0-9]*//" | sort | uniq -c | head'; done
ssh -n debian@10.10.0.11 'sudo docker exec openvswitch_vswitchd ovs-appctl bfd/show | grep -E "^----|Local Session State"'   # up towards each other chassis
```

A dropped source of the lab that should have been accepted (the three nodes, the bastion, the
tailnet's `10.255.255.1` on an opened port) is a missing rule. After the three nodes, the smoke
test of section 5, with a live migration between the computes before the load balancer's part
(the instances' disks are local, so the migration copies them; microversion 2.30 lets the CLI
name the host and leaves the copy to Nova):

```bash
O --os-compute-api-version 2.30 server migrate --live-migration --host os-cmp02 --wait smoke-os-cmp01   # about 40 s
O server show smoke-os-cmp01 -f value -c status -c OS-EXT-SRV-ATTR:host                                # os-cmp02 ACTIVE
S ${F[os-cmp01]} 'uptime; grep -E " vd[a-z]$" /proc/partitions'                                        # not rebooted; the volume still there
```

Then the back ends must not answer the bastion or `core` while the APIs do:

```bash
for ip in 10.10.0.10 10.10.0.12; do ssh -o LogLevel=error debian@$ip 'for t in 10.10.0.11:3306 10.10.0.11:5672 10.10.0.11:6641 10.10.0.11:3260 10.10.0.21:16509; do
  timeout 3 bash -c "exec 3<>/dev/tcp/${t%:*}/${t#*:}" 2>/dev/null && echo "$(hostname) -> $t OPEN (wrong)" || echo "$(hostname) -> $t closed"; done'; done
ssh -o LogLevel=error debian@10.10.0.10 'curl -sS -o /dev/null -w "%{http_code}\n" https://api-int.akasha.internal:5000/'   # 300
```

**Rollback of one node**: on it, `sudo systemctl disable akasha-firewall.service; sudo nft
delete table inet akasha`. Do not run the role again (`--tags firewall`, or the playbook without
tags) before the cause is fixed: it loads the rules again. Without SSH, use the node's serial
console (runbook `lab-vms.md`).

## 9. Computes without KVM's async page faults

The computes are VMs that run VMs. When `insa` swaps their memory, its KVM may send them an
async page fault while their kernel runs, and they panic (ADR-0078, `os-cmp01` on 2026-12-26:
`Kernel panic - not syncing: Host injected async #PF in kernel mode` in its serial console on
`insa`). The role `os_node_prep` adds `no-kvmapf` to their kernel's arguments; it is active from
the next boot. Until then the node checks (`os_node`, tag `node`) fail on the computes: run the
role with `--tags prep` only.

From the laptop, in `infra/ansible`:

```bash
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep --limit os-cmp01,os-cmp02 --check --diff -e "@$HOME/akasha-private/lab_vms.yml"
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep --limit os-cmp01,os-cmp02 -e "@$HOME/akasha-private/lab_vms.yml"   # Update GRUB on both
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep --limit os-cmp01,os-cmp02 -e "@$HOME/akasha-private/lab_vms.yml"   # changed=0
```

Then reboot one compute at a time, with `check` and `rb` of section 2. Its instances stop with it
and stay `SHUTOFF` afterwards (Nova's default): list them first, start them again after.

```bash
ssh -o LogLevel=error debian@10.10.0.21 'sudo docker exec nova_libvirt virsh list --all'
rb 10.10.0.21
ssh -o LogLevel=error debian@10.10.0.21 'grep -oE "console=ttyS0[^ ]*|no-kvmapf" /proc/cmdline
  sudo docker ps --format "{{.Names}} {{.Status}}" | grep -E "^(nova_compute|nova_libvirt|ovn_controller) "'
# console=ttyS0,115200, no-kvmapf; the three containers Up
```

Then `10.10.0.22` the same way, and the node checks on both:
`uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags node --limit os-cmp01,os-cmp02 -e "@$HOME/akasha-private/lab_vms.yml"`.

**Rollback**: on the compute, `sudo rm /etc/default/grub.d/akasha-no-kvmapf.cfg && sudo update-grub`,
remove the compute from `os_node_prep_nested_hypervisors`, reboot.

## Failure modes

* **A compute restarted by itself, its instances `SHUTOFF`, Nova logs "Instance shutdown by
  itself"**: read the end of its serial console on `insa`
  (`/var/log/libvirt/qemu/<node>-serial.log`) for `Kernel panic`. "Host injected async #PF":
  `no-kvmapf` is missing (section 9).

* **`kolla_certificates_dir` / "certificate file is not found"** (prechecks): no `read` in this
  session, or `clean` already ran.
* **`os_node_prep` fails after `bootstrap-servers`: "Docker is not the pinned versions"**: a
  pinned version left Docker's repository, and apt installed the newest one without an error.
  Choose another release past the cooldown, change `globals.d/50-docker.yml` and the role
  `os_node_prep` together, and install it (`apt-get install --allow-downgrades` on the node, or
  `bootstrap-servers` again).
* **RabbitMQ fails after a node's reboot, `/etc/hosts` has `127.0.1.1 <name>`**: cloud-init ran
  again (`/etc/cloud/cloud-init.disabled` missing, a rebuilt VM): run `os_node_prep`, then
  `K bootstrap-servers` to put Kolla's block back.
* **An instance stays in `ERROR` with "No valid host"**: `O compute service list` shows the
  compute down, or the flavor does not fit (`reserved_host_memory_mb` 2304: 5239 MiB of
  instances on each compute, ADR-0055).
* **The floating IP does not answer**: `O network agent list` (OVN controllers and gateways up),
  the security group's ICMP rule, then `ip -br link` on the compute (`ext` up, in `br-ex`).
* **The floating IP answers ping but SSH is refused for the key**: the instance did not get
  the key from the metadata service. `O console log show smoke-<host>` shows what CirrOS
  fetched; check the OVN Metadata agent of that compute.
* **A later `deploy` stops on "MariaDB cluster exists but is stopped"**: the volume `mariadb`
  exists, so Kolla expects a running cluster, and nothing answers on port 3306 (after a cold
  boot of `os-ctl01`, open question A1). `K mariadb-recovery`, then `deploy` again.
* **Volumes fail to write, `cinder-volumes-pool` near 100 %** (`sudo lvs cinder-volumes` on
  `os-ctl01`): the thin pool is full. Delete volumes or snapshots, or grow the pool; open
  question B19.
* **`curl` from the laptop: "Could not resolve host"**: the laptop does not use the lab's DNS.
  Give the address with `--resolve <name>:<port>:<VIP>`.
* **`docker stats` shows cAdvisor with hundreds of MiB or more**: read its cgroup.
  `slab_reclaimable` is the kernel's cache of the directories cAdvisor walks for its metric
  `disk`; `MemAvailable` counts it as free, but on `insa` it stays in QEMU's memory (ADR-0056
  Updates). `globals.d/30-services.yml` disables `disk`: check that the override is still
  there, and still Kolla's flags plus `disk,diskIO`, after a bump of Kolla.

  ```bash
  ssh debian@10.10.0.11 'p=$(pgrep -f "^/opt/cadvisor"); grep -E "^(anon|slab_reclaimable) " /sys/fs/cgroup$(cut -d: -f3 /proc/$p/cgroup)/memory.stat'
  ```
* **Series that cAdvisor no longer exports still show in queries**: for five minutes after the
  change. cAdvisor's samples carry timestamps, and Prometheus writes no staleness marker for
  those (`track_timestamps_staleness` is false). Read cAdvisor's own `/metrics` on the node
  (port 18080) instead.
