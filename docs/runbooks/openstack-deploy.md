# OpenStack: deploy and smoke test

Design:
* [ADR-0054](../adr/0054-first-openstack-deployment.md): services, memory tuning, tenant MTU,
  Docker and images, credentials, smoke test;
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

On the bastion:

```bash
sudo -iu akasha
cd ~/akasha/infra/kolla
K() { mise exec -- uv run --locked kolla-ansible "$@" --configdir . -i multinode; }
O() { OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal \
        mise exec -- uv run --locked openstack "$@"; }
# … the step's commands …
akasha-kolla-passwords clean          # at the end; the timer removes a forgotten copy after 8 hours
```

## 1. Prepare the nodes (once)

From the laptop, in `infra/ansible`. The role `os_node_prep`, on the three nodes:
* disables cloud-init after the first boot (`/etc/cloud/cloud-init.disabled`): the nodes'
  user-data has `manage_etc_hosts: true`, which would put back `127.0.1.1 <name>` in
  `/etc/hosts` at every boot and break RabbitMQ;
* pins Docker's packages that Kolla does not pin, blocks `docker-buildx-plugin` and
  `docker-compose-plugin`, and checks the installed versions once Docker is there;
* on `os-ctl01`, creates Cinder's volume group `cinder-volumes` on the blank disk
  `/dev/disk/by-id/virtio-lv_cinder`. It refuses any disk that is not `lv_cinder` (serial),
  blank, or already that volume group.

```bash
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep --check --diff -e @~/akasha-private/lab_vms.yml
# the dry run already stops on os-ctl01: "… is blank. Creating the volume group … run again with
# -e os_node_prep_cinder_confirm=true"; nothing was written
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e @~/akasha-private/lab_vms.yml \
  -e os_node_prep_cinder_confirm=true                               # writes to the whole disk
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e @~/akasha-private/lab_vms.yml   # changed=0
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
uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags prep -e @~/akasha-private/lab_vms.yml   # changed=0, no failure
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
* **`--use-test-images`:** Kolla's `quay.io` images are test images. The owner chose to use
  them for now (ADR-0054 Updates, open question B17).
* **`--limit baremetal`:** the precheck "passwordless sudo" would fail on `localhost`.
  `akasha` has no sudo (ADR-0040), and a deployment does not need it on the bastion.

## 4. Deploy

```bash
K deploy
```

A failed `deploy` can be run again: it continues where the state is. Then, in the same session:

```bash
O endpoint list -c "Service Name" -c Interface -c URL --sort-column "Service Name"   # https://api-int… and https://api…
O compute service list; O network agent list; O volume service list               # all up
(exec 3<>/dev/tcp/10.10.0.101/3306) 2>/dev/null && echo "3306 OPEN on .101 (wrong)" || echo "3306 closed on .101"
openssl s_client -starttls mysql -connect api-int.akasha.internal:3306 -verify_return_error \
  -CAfile /usr/local/share/ca-certificates/akasha-root-ca.crt </dev/null 2>/dev/null | grep -E "^subject=|Verify return code"
```

From the laptop, which does not trust the lab's root (ADR-0047):

```bash
for h in api-int api; do curl -sS --cacert infra/pki/akasha-root-ca.crt https://$h.akasha.internal:5000/v3 | jq -r .version.id; done
curl -sS https://api.akasha.internal:5000/v3 2>&1 | tail -1                               # fails: unknown CA
```

## 5. Smoke test

In a Kolla session, with the admin's project cloud. Everything is created with the prefix
`smoke-` and deleted at the end. The CirrOS image is checked against its SHA-256 before use.

```bash
cd ~ && curl -sSfLO https://download.cirros-cloud.net/0.6.3/cirros-0.6.3-x86_64-disk.img   # redirects to GitHub
echo "7d6355852aeb6dbcd191bcda7cd74f1536cfe5cbf8a10495a7283a8396e4b75b  cirros-0.6.3-x86_64-disk.img" | sha256sum -c
cd ~/akasha/infra/kolla
O network create --external --provider-network-type flat --provider-physical-network physnet1 smoke-ext
O subnet create --network smoke-ext --subnet-range 10.20.0.0/24 --gateway 10.20.0.1 --no-dhcp \
  --allocation-pool start=10.20.0.100,end=10.20.0.250 smoke-ext-subnet
O network create smoke-net
O network show smoke-ext -c mtu -f value; O network show smoke-net -c mtu -f value               # 1500, 1500
O subnet create --network smoke-net --subnet-range 192.168.100.0/24 --dns-nameserver 10.20.0.1 smoke-subnet
O router create smoke-router
O router set --external-gateway smoke-ext smoke-router
O router add subnet smoke-router smoke-subnet
O image create --disk-format qcow2 --container-format bare --file ~/cirros-0.6.3-x86_64-disk.img smoke-cirros
O flavor create --vcpus 1 --ram 256 --disk 1 smoke-tiny
O security group create smoke-sg
O security group rule create --protocol icmp smoke-sg
O security group rule create --protocol tcp --dst-port 22 smoke-sg
for c in os-cmp01 os-cmp02; do
  O server create --flavor smoke-tiny --image smoke-cirros --network smoke-net --security-group smoke-sg \
    --availability-zone nova:$c --wait smoke-$c
  fip=$(O floating ip create smoke-ext -f value -c floating_ip_address)
  O server add floating ip smoke-$c "$fip"
  echo "$c $fip"
done
O server list -c Name -c Status -c Networks --long -c Host
```

From the bastion, for each floating IP (the router lets `br-mgmt` reach `br-ext`, ADR-0037):

```bash
ping -c 3 <fip>
ping -c 3 -M do -s 1472 <fip>          # 1500 bytes through br-ext (distributed FIP: not through tun)
```

The tenant MTU over Geneve, between the two computes: log in to one instance (CirrOS's user
`cirros`, its published default password `gocubsgo`) and ping the other's fixed address:

```bash
ssh cirros@<fip of smoke-os-cmp01>
ip link show eth0 | grep -o "mtu [0-9]*"         # mtu 1500 (from OVN's DHCP)
ping -c 3 -s 1472 <fixed IP of smoke-os-cmp02>   # 1500-byte packets across tun
exit
```

A volume, on one instance:

```bash
O volume create --size 1 smoke-vol
until [ "$(O volume show smoke-vol -c status -f value)" = available ]; do sleep 2; done
O server add volume smoke-os-cmp01 smoke-vol
until [ "$(O volume show smoke-vol -c status -f value)" = in-use ]; do sleep 2; done
```

Delete everything, in this order:

```bash
O server remove volume smoke-os-cmp01 smoke-vol
until [ "$(O volume show smoke-vol -c status -f value)" = available ]; do sleep 2; done
O volume delete smoke-vol
for c in os-cmp01 os-cmp02; do O server delete --wait smoke-$c; done
for f in $(O floating ip list --network smoke-ext -f value -c ID); do O floating ip delete "$f"; done
O router remove subnet smoke-router smoke-subnet; O router unset --external-gateway smoke-router
O router delete smoke-router; O subnet delete smoke-subnet; O network delete smoke-net
O subnet delete smoke-ext-subnet; O network delete smoke-ext
O security group delete smoke-sg; O flavor delete smoke-tiny; O image delete smoke-cirros
rm -f ~/cirros-0.6.3-x86_64-disk.img
```

## Failure modes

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
  compute down, or the flavor does not fit (`reserved_host_memory_mb`, ADR-0054).
* **The floating IP does not answer**: `O network agent list` (OVN controllers and gateways up),
  the security group's ICMP rule, then `ip -br link` on the compute (`ext` up, in `br-ex`).
