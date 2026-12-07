---
status: accepted
date: 2026-11-28
decision-makers: dhuy21
---

# The first OpenStack deployment: services, memory tuning, tenant MTU, software sources

## Context and Problem Statement

P2 step 5 deploys OpenStack 2026.1 with Kolla-Ansible on `os-ctl01`, `os-cmp01` and `os-cmp02`
(ADR-0006, ADR-0041). Steps 1 to 4 prepared the access, the toolchain, the passwords and TLS
(ADR-0050 to ADR-0053). Before the first `deploy`, some choices are still open:
* which services run;
* how much memory they may take on an 8 GB controller (ADR-0030; open question A2 measures it
  in step 6);
* the tenant networks' MTU (open question B2);
* where Docker and the OpenStack images come from;
* where the admin's credentials live;
* what proves that the cloud works.

What Kolla does, read in the source of the pinned commits (kolla-ansible `d9658dc`,
ansible-collection-kolla `25c561e`), VERIFIED:
* **`kolla-ansible bootstrap-servers`** runs the role `openstack.kolla.baremetal` on every node:
  * `/etc/hosts`, journald, the sysctl `net.ipv4.ping_group_range`;
  * packages, then Docker CE from Docker's apt repository (`enable_docker_repo: true`). Only
    the package `docker-ce` can be pinned (`docker_apt_package_pin`), and it is not by
    default;
  * the user `kolla`, Docker's Python SDK, `/etc/kolla`;
  * libvirt's AppArmor profile is disabled; `ufw` or `firewalld` is disabled if present;
  * a systemd unit `kolla.target`.
* **Images** come from `quay.io/openstack.kolla/<name>:2026.1-debian-trixie`. That tag moves:
  Kolla's CI rebuilds the images under it.
* **Defaults:** `enable_heat`, `enable_horizon` and `enable_fluentd` are on;
  `enable_cinder` is off, and `enable_cinder_backup` follows it on. Skyline and Valkey are
  off. On Debian, Cinder's LVM back end exports volumes with `tgtadm`.
* **Memory:**
  * MariaDB's buffer pool is 40 % of the host's memory (research/03);
  * `openstack_service_workers` is min(vCPUs, 5) and `openstack_service_rpc_workers` is
    min(vCPUs, 3);
  * `memcached_max_memory` is 256 MB.
* **`kolla-ansible post-deploy`** writes `clouds.yaml`, `admin-openrc.sh` and
  `admin-openrc-system.sh`, with the admin's password, to the configuration directory on the
  bastion's disk.
* **Neutron's MTU** (`neutron` `stable/2026.1`, `plugins/ml2/drivers/`):
  * a Geneve network's MTU is min(`global_physnet_mtu`, `path_mtu` if set) − 20 (IPv4
    header) − `max_header_size`. Kolla sets `max_header_size` to 38, so the default is 1442;
  * a flat network's MTU is min(`global_physnet_mtu`, its entry in
    `physical_network_mtus`);
  * Kolla has no variable for either: they go into configuration overrides.

  The underlay `br-tun` and the nodes' `tun` NICs already have MTU 9000 (ADR-0006, ADR-0041);
  `br-ext` has 1500.

## Decision Drivers

* The controller has 8 GB. Comparable deployments measured 10–12 GB (research/03), so the
  first deployment must not be the one that runs out of memory.
* Every piece of software is pinned or recorded, and no new version is used before the 6-day
  cooldown (ADR-0022).
* No password on a disk (ADR-0052).
* The tenants, and later the K3s pods, see the MTU that ordinary networks have, without
  fragmentation on the way out.
* The cloud is proved by using it, not by reading its service list.

## Considered Options

* **Tenant MTU (B2):**
  * **1500 on the jumbo underlay**: `global_physnet_mtu` 9000, `path_mtu` 1558,
    `physical_network_mtus` `physnet1:1500`;
  * 1442 (the default, nothing set);
  * 8942 for the tenants (jumbo frames up to the instances).
* **Horizon:**
  * **off for now, decided after the measurement of step 6**;
  * on.
* **Memory:**
  * **the low-RAM tuning of research/03 from the first deployment**;
  * Kolla's defaults, tuned after measuring.
* **Docker:**
  * **Docker CE, pinned to a version past the cooldown**;
  * Docker CE, the latest at each bootstrap;
  * Debian's `docker.io`.
* **Images:**
  * **Kolla's tag, pulled once as its own step, digests recorded**;
  * a registry in the lab, pinned by digest.
* **Admin credentials:**
  * **no `post-deploy`; `akasha-kolla-passwords read` writes a `clouds.yaml` on the tmpfs**;
  * `post-deploy`, then moved to the tmpfs.
* **Smoke test:**
  * **full, with CirrOS**;
  * the service lists only;
  * full, with Debian 13.

## Decision Outcome

Chosen by the owner on 2026-11-28 (the options in bold). It answers open question B2.

* **Services** (`infra/kolla/globals.d/30-services.yml`):
  * Keystone, Glance (file back end on `os-ctl01`), Nova, Placement, Neutron with OVN and
    distributed floating IPs (ADR-0006);
  * Cinder with the LVM back end on `os-ctl01`, in the volume group `cinder-volumes` on the
    raw disk `lv_cinder` (ADR-0041). An akasha role creates that volume group in step 5c,
    only on a blank disk and with the owner's explicit confirmation;
  * off: Heat, fluentd, `cinder_backup`, Horizon (for now), Skyline;
  * later: Octavia and Kolla's Prometheus in step 7, `mariabackup` in step 8.
* **Memory** (`globals.d/40-tuning.yml` and `config/galera.cnf`), all ESTIMATED and measured
  in step 6:
  * one API worker and one RPC worker per service;
  * Galera `innodb_buffer_pool_size` 512 MB, `max_connections` 1000, no
    `performance_schema`;
  * RabbitMQ with an absolute memory watermark of 512 MiB;
  * memcached 64 MB.

  `reserved_host_memory_mb` keeps Nova's default (512) until step 6 measures it.
* **Tenant MTU (B2)** (`config/neutron.conf`, `config/neutron/ml2_conf.ini`):
  * `global_physnet_mtu = 9000`, the real underlay;
  * `[ml2] path_mtu = 1558`, so Geneve networks get 1558 − 20 − 38 = **1500**;
  * `physical_network_mtus = physnet1:1500`, so the flat external network on `br-ext` keeps
    1500.

  Tenants and the K3s pods (P4: 1450) see ordinary MTUs. Nothing larger than 1500 ever has to
  leave through `br-ext`.
* **Docker:** Docker CE from Docker's repository, as Kolla tests it.
  * `docker-ce` is pinned with `docker_apt_package_pin`, and `docker-ce-cli` and
    `containerd.io` by an akasha apt preferences file;
  * each version past the cooldown on the day of step 5c (for `docker-ce`, `5:29.10.0`,
    published 2026-11-18, unless a fix comes first);
  * a newer version is a change of its own.
* **Images:** Kolla's tag `2026.1-debian-trixie`.
  * `kolla-ansible pull` is a step of its own (5d), and the digest of every image is recorded
    in this ADR's Implementation;
  * a later pull is a deliberate change, like an upgrade.
* **Admin credentials:**
  * `post-deploy` is never run;
  * `akasha-kolla-passwords read` also writes `clouds.yaml` on the tmpfs, from
    `keystone_admin_password`, with two clouds:
    * the admin in the project `admin`;
    * the admin with the system scope, which Secure RBAC needs for system-wide calls.

    Both use the internal endpoint and the system CA bundle;
  * the `openstack` CLI comes from a new uv dependency group `openstack`, pinned in
    `uv.lock`, installed on the bastion only.
* **Smoke test** (step 5f), from the bastion:
  * a flat external network on `physnet1`, `10.20.0.0/24`, with floating IPs from `.100` to
    `.250`;
  * a tenant network and a router;
  * a CirrOS image, with a pinned checksum;
  * one instance on each compute, each reached through its floating IP from the bastion;
  * one Cinder volume attached to an instance;
  * then everything is deleted;
  * the checks of ADR-0053 after deployment run in step 5e.

### Consequences

* Good, because the first deployment starts from the settings most likely to fit 8 GB, and
  step 6 measures them instead of guessing.
* Good, because the tenant MTU is the ordinary 1500 everywhere: no fragmentation at the edge,
  and no MTU surprises later for Kubernetes.
* Good, because Docker and the images are known versions, the same on the three nodes, and a
  rebuild in a month does not silently bring newer ones.
* Good, because the admin password follows the other passwords: OpenBao, then the tmpfs for
  a run.
* Bad, because 1500 is also the largest MTU a tenant network may ask for (INFERRED: Neutron
  refuses a larger `--mtu`; checked in step 5f). That is the intent, but it must be known.
* Bad, because Docker's security fixes arrive only when the pin is moved, by hand.
* Bad, because the images' tag is not a digest: an accidental `pull` would bring rebuilt
  images. The recorded digests show the difference.
* Bad, because no Horizon until step 6.
* Neutral: `bootstrap-servers` changes the nodes, which are akasha's (ADR-0027). It installs
  a third-party apt repository (Docker's, signed) and disables libvirt's AppArmor profile, as
  Kolla requires.

### Confirmation

* **Step 5c:** each node runs the pinned Docker. `/etc/apt/preferences.d/` holds the three
  pins. The volume group `cinder-volumes` exists on `lv_cinder`.
* **Step 5d:** `prechecks` passes, and the digests are recorded.
* **Step 5e:**
  * `deploy` succeeds;
  * the checks of ADR-0053 after deployment pass;
  * `openstack network agent list` and `compute service list` show every agent up;
  * a new Geneve network has MTU 1500, and the external network 1500.
* **Step 5f:** the smoke test passes, and the instance sees MTU 1500 on its interface.

### Implementation (2026-11-28): step 5c

Code from PR #99; applied on the lab on 2026-11-28. Steps 5d to 5f add their own sections.

* **The bastion** (`bastion.yml --tags toolchain,kolla_passwords`):
  * the first run reported `changed=3`: the checkout `977a71f`, `uv sync` with the group
    `openstack`, and the helper. The second run reported `changed=0`;
  * `openstack 10.5.0`, and `uv sync --locked --group kolla --group openstack --check` makes no
    changes.
* **`os_node_prep`** (`openstack-nodes.yml --tags prep`):
  * before it ran, on `os-ctl01`, `lv_cinder` was `vdb`, 120 GiB, blank (`blkid` rc 2);
  * the dry run stopped on `os-ctl01` at the confirmation, as designed;
  * confirmed by the owner, the run created `cinder-volumes` (1 PV `/dev/vdb`, 120.00 GiB, no
    LV), and wrote `cloud-init.disabled` and the Docker pins on the three nodes;
  * the second run, without the confirmation, reported `changed=0`.
* **`bootstrap-servers`:**
  * the three nodes each reported `changed=21`, with `failed=0`;
  * the next run of `os_node_prep` reported `changed=0`. So the installed versions are the
    pinned ones (Docker 29.10.0), without the buildx and compose plugins;
  * `daemon.json` has `iptables` false, `bridge` none and `ip-forward` false, so Docker adds no
    firewall rule;
  * Docker's key is `9DC858229FC7DD38854AE2D88D81803C0EBFCD88`;
  * `open-iscsi` was removed;
  * `getent ahostsv4 <name>` gives only the node's 10.10.0.x address, which RabbitMQ's
    precheck asks. `/etc/hosts` holds Kolla's block and no `127.0.1.1` line.
  * Kolla creates no user `kolla` (`create_kolla_user` is false): it works as `debian`. The
    Context above is wrong on that point.
* **A reboot of each node** (`os-cmp02`, `os-cmp01`, `os-ctl01`, one at a time, waiting for a new
  `boot_id`). Each node came back with:
  * cloud-init `disabled`, and `/etc/hosts` unchanged;
  * the three NICs (`ext` up without an address), MTU 9000 on `tun`;
  * the router as gateway and DNS server, and chrony synchronised;
  * Docker active, and `cinder-volumes` still in place on `os-ctl01`.

  The network that cloud-init wrote at the first boot holds without it (VERIFIED).
* **The first reboot check proved nothing.** Waiting for SSH only returned before the node went
  down. The runbook now waits for a new `boot_id`.

### Implementation (2026-11-29): step 5d

* **`kolla-ansible pull`:**
  * `exit=0`, `failed=0` on all hosts;
  * `os-ctl01` got 31 images and each compute 10;
  * each node's free disk dropped by about 5 GB, to 50 GB on `os-ctl01` and 88 GB on each
    compute;
  * the bastion's available memory fell to 316 MiB at its lowest during the pull (484 MiB
    before), a figure for open question A2.
* **The images:** `quay.io/openstack.kolla/<name>:2026.1-debian-trixie`, pulled on
  2026-11-28.
  * There are 34 different images. An image present on several nodes has the same digest on
    each.
  * There are none for Heat, Horizon or fluentd.
  * On `os-ctl01`, `ovn-sb-db-relay` is new in 2026.1, and `nova-novncproxy` (instance consoles)
    is on by default.
  * The computes run `nova-compute`, `nova-libvirt`, `nova-ssh`, `ovn-controller`,
    `openvswitch-*`, `neutron-metadata-agent`, `iscsid`, `cron` and `kolla-toolbox`.

  | Image | Digest |
  |---|---|
  | `cinder-api` | `sha256:f6eb0c91bbc65697fd1363cd041d7829da9925b10ee63f3981629604fb57b2a9` |
  | `cinder-scheduler` | `sha256:9e0e758fad0576f99a4448b2885377c813106aa2b6b00b68bc7193d4531103c8` |
  | `cinder-volume` | `sha256:50e0fe8474588efebdfd05c796038b0384bc7269044edbe28fd12f0e4d710394` |
  | `cron` | `sha256:f106f439d3b39470dca8a7c420066e2c13a9f315f6293e0aaa1a58be35b90b27` |
  | `glance-api` | `sha256:f8fea6c7d1e90da396ab5d23ec5833de69498a3be5ccc70a3b28c33933774eea` |
  | `haproxy` | `sha256:4190ece890652a2a00cc782433dd4d54b5001a405c8887e15bc1a4d30625e2b2` |
  | `iscsid` | `sha256:40cbfd0a148a9b2c2a8446a7de7d3a6a3d718b5b8685dc58a2940a51daa892f0` |
  | `keepalived` | `sha256:7b17ae9f3033b3b70363cdd191238f2174920a7d98454cca2e8670c46bb0bf10` |
  | `keystone-fernet` | `sha256:2994a7e5fffe8c92a348c826b79900d792c122660ca0d1428b2d89e0dedc417c` |
  | `keystone` | `sha256:b72aa654ff752592ce078b0cedd2591546dc49baaea5f11467229fe6987bfdbb` |
  | `keystone-ssh` | `sha256:d0d5d368f8e16b96a483211a2c51ee8f69c0cb763ddb9d6b6103281a5a20734a` |
  | `kolla-toolbox` | `sha256:a2bdc1c0236aae5fee357d1b8747fad7159bc4baf4c75a2cdc07732d4d4f014a` |
  | `mariadb-server` | `sha256:7d776c82bc0aff4ce61dd22ad4544760785c1debc928e1127183ff37a457de97` |
  | `memcached` | `sha256:bf04b606e7edf9cb16800fd255eebd3f68c54519c58b748f364b28c03eb8b080` |
  | `neutron-metadata-agent` | `sha256:8a68aa03f502289c85352ed40d61c5374cb9a48b30c486b1af77c473c1f18783` |
  | `neutron-server` | `sha256:3373b7fc7f7193ac37f6cd37e871be20791289c33db12847cbb00b5129f4bc69` |
  | `nova-api` | `sha256:b78dbeb5bbc281eb676ed00d958092f759cfb38c78ef236efbb78774ad0d931d` |
  | `nova-compute` | `sha256:d06e2b654eaa304b75bfff5f4ce32f21c0246bd60385f9b1037b98511a95cdb8` |
  | `nova-conductor` | `sha256:6aa767b6eacfad0ee53d70a4f060c3ccf94c41c24dd7f2ebeda66be6f94b614e` |
  | `nova-libvirt` | `sha256:8f89a446028629124bebcbdd443e7b786998f63b9a1224f4ab94961ef88a7082` |
  | `nova-novncproxy` | `sha256:9a8c739ebd439e2d82192e0e440b16051e7a1e0694595374f1caf921d04633e1` |
  | `nova-scheduler` | `sha256:0059faf4b33be2dfc0d62928a2fac974d5fd6284ad1731e63c7b4841731a602b` |
  | `nova-ssh` | `sha256:c8089275501deab68178752437ab80ca39ac1d412faf86d7c3b88ff0d3b22dd8` |
  | `openvswitch-db-server` | `sha256:f0eca41216f41c2321d47cf0429258201883a640a3380b75f0313abe96251fc8` |
  | `openvswitch-vswitchd` | `sha256:32d7e0eef0af613fb81f5577e28cfbf4221d27fc133d7c5480ec1a4015e3e217` |
  | `ovn-controller` | `sha256:76077d7e73bec69d80a3d226dc499abbd98e414ad18cb7063c5332da64955bd6` |
  | `ovn-nb-db-server` | `sha256:ac22c72d495c4ea8d40412d3fca2b40a75a9aa950333772fd386f584501e5b05` |
  | `ovn-northd` | `sha256:79a9b099df4bd0f37ff0fb83930943aaf4d9695d26c3e54aedac372a32bd7730` |
  | `ovn-sb-db-relay` | `sha256:72eafd4558df59e447b49189284312eff025d991d61539bd975c47a6797c1ae9` |
  | `ovn-sb-db-server` | `sha256:46a1b8621260d99ea61a513728b13d2ff687dcefdcae2e71c1bb8a066706f795` |
  | `placement-api` | `sha256:0b9f8edfc2318d7d2cc19b1bb3b2b99e62442b9ff7e3fe056d5054bb16b6e402` |
  | `proxysql` | `sha256:18c6a2e15c9735ee674059a6f097f592c4dc29831e902b52790d6519cccb6db6` |
  | `rabbitmq` | `sha256:6bebb7d04a2af8315b34407b48e7884dc31aba07a2c4023075a1a4899b3581b4` |
  | `tgtd` | `sha256:eaf743f63c4a37a2bb0d85e3ce79cfe58eb3c97c5231c8700c7ad8b7e7ea7f21` |

* **`kolla-ansible prechecks`:**
  * the first run failed in two places (Updates, 2026-11-29);
  * with `--limit baremetal --use-test-images`, it reported `exit=0` and `failed=0` on the three
    nodes: 122 checks on `os-ctl01`, 43 on each compute.

### Implementation (2026-11-29): steps 5e and 5f

**Step 5e, `kolla-ansible deploy`,** in a new Kolla session:
* `exit=0` after 16 minutes, `failed=0` everywhere:

  | Host | ok | changed | skipped | ignored |
  |---|---|---|---|---|
  | `localhost` (the bastion) | 4 | 0 | 0 | 0 |
  | `os-ctl01` | 452 | 281 | 323 | 1 |
  | `os-cmp01` | 109 | 75 | 81 | 0 |
  | `os-cmp02` | 106 | 73 | 76 | 0 |

  * `localhost` only gathers facts and groups hosts (the play `hosts: all` of `site.yml`).
  * The one `fatal` is ignored by design. "Check MariaDB service port liveness" waits for
    MariaDB on port 3306 (`lookup_cluster.yml`, `ignore_errors: true`); on a first deployment
    nothing answers. Kolla decides that the cluster is new because the Docker volume `mariadb`
    did not exist before, and bootstraps it (`bootstrap_cluster.yml`, VERIFIED).
* **The checks of ADR-0053** after deployment passed (its Implementation, 2026-11-29).
* **Services:**
  * `nova-scheduler` and `nova-conductor` on `os-ctl01`, `nova-compute` on both computes: all
    `enabled up`;
  * an OVN Controller Gateway agent and an OVN Metadata agent on each of the three nodes, all
    alive. All three nodes are gateway chassis: Kolla sets `enable-chassis-as-gw` on every
    host of `[ovn-controller-network]` (VERIFIED, `ovn-controller/tasks/setup-ovs.yml`);
  * `cinder-scheduler` and `cinder-volume` (`os-ctl01@lvm-1`): `up`;
  * no container unhealthy, restarting or exited: 35 run on `os-ctl01`, 10 on each compute.
* **Memory,** figures for open question A2 (MiB, `MemAvailable`):

  | Host | Total | Before | Lowest during `deploy` | Settled after |
  |---|---|---|---|---|
  | `os-ctl01` | 7947 | 7292 | 3503 (still falling at the end) | 3170 |
  | each compute | 7543 | | | about 6170 |
  | the bastion | | | 225 | |

  * On `os-ctl01`, MariaDB takes 314 MiB, and each Neutron process 170 to 280 MiB
    (`docker stats`). Nothing swaps: the nodes have no swap.
  * The bastion's tmpfs held 3 MiB at most (32 MiB), the log of `deploy` 568 KiB.

**Step 5f, the smoke test,** from the bastion, in the same kind of session:
* the CirrOS 0.6.3 image matched its SHA-256;
* `smoke-ext` (flat, `physnet1`) and `smoke-net` (Geneve) both got MTU 1500;
* one instance on each compute, `ACTIVE`;
* SSH into both with a key that only the metadata service could have given them, and
  `eth0` at `mtu 1500` (from OVN's DHCP);
* from the bastion, each floating IP answered ping, also with 1472-byte packets that may not
  fragment (`-M do`);
* 1472-byte pings between the two instances, across the Geneve tunnel on `tun`, answered;
* a 1 GiB volume went `available`, then `in-use`, and the instance saw it as `vdb`;
* then everything named `smoke-` was deleted (none left), and the session closed.

Two changes to the smoke test, chosen by the owner: an SSH key made for the test on the tmpfs
instead of CirrOS's published password, and a security group that lets only the bastion in
(SSH and ping; ping also between the instances).

Not checked: that Neutron refuses a tenant network above 1500 (Consequences, INFERRED).

**Cinder runs thin.** After the cleanup, the volume group `cinder-volumes` still holds one
LV, `cinder-volumes-pool`, a thin pool of 114 GiB at 0 % data. Cinder's `lvm_type` defaults to
`auto`, "thin when supported", and the driver creates that pool when it starts; Kolla sets
neither (VERIFIED: Cinder `stable/2026.1`, `cinder/volume/drivers/lvm.py`). With
`max_over_subscription_ratio` at its default 20.0 (`cinder/volume/driver.py`), volumes may
add up to 20 times the pool. If the pool fills, every volume's writes fail. Open question B19
decides it with P3's quotas.

## Updates

* 2026-11-28, from the code and its independent review (P2 step 5b), with the owner's choices:
  * **Missing from the configuration until now, decided in ADR-0006:**
    * `neutron_ovn_distributed_fip: true` (Kolla's default is false);
    * `[ovn-controller-network]` listing the three nodes (Kolla's sample lists the group
      `network` only, so `os-ctl01` alone).
  * **`/etc/hosts`.** The nodes' user-data has `manage_etc_hosts: true`. It wins over the
    `cloud.cfg.d` file Kolla writes, so at every boot cloud-init would put back
    `127.0.1.1 <name>` and drop Kolla's entries. RabbitMQ needs the name on the management
    address. The owner chose to disable cloud-init on the three nodes after the first boot:
    `/etc/cloud/cloud-init.disabled`, written by `os_node_prep`. A reboot of each node checks
    that the network and the name hold.
  * **Docker:**
    * apt installs the newest version without an error when a pinned version is gone
      (VERIFIED). So `os_node_prep` checks the installed versions after `bootstrap-servers`
      and fails otherwise;
    * `docker-buildx-plugin` and `docker-compose-plugin`, recommended by `docker-ce-cli` and
      not needed by Kolla, are blocked (Pin-Priority -1);
    * the pinned versions: `docker-ce`, `docker-ce-cli` and `docker-ce-rootless-extras`
      `5:29.10.0` (2026-11-18), `containerd.io` `2.4.2-4` (2026-11-16).
  * **RabbitMQ:** quorum queues' write-ahead log may hold 512 MiB by default, as much as the
    watermark. It is capped at 64 MiB (`raft.wal_max_size_bytes`).
  * **What `bootstrap-servers` does on Debian** is less than the Context says:
    * journald and `ping_group_range` are RedHat only;
    * libvirt's AppArmor profile is removed on Ubuntu only;
    * it removes `open-iscsi` (iscsid runs in a container).
  * **Cinder's disk** is written through `/dev/disk/by-id/virtio-lv_cinder`, the disk the
    role checks by its serial.
  * **Smoke test.** With distributed floating IPs, a ping to a floating IP does not cross the
    Geneve tunnel. The MTU is proved between two instances on the two computes.

* 2026-11-29, from the first `kolla-ansible prechecks` (P2 step 5d), with the owner's choices:
  * **Kolla's images are test images.** The precheck "Check if using quay.io/openstack.kolla
    images" refuses them: "meant only for testing purposes", unless `--use-test-images` is
    given (VERIFIED: `prechecks/tasks/registry_checks.yml`, and only `prechecks` takes the
    flag).
    * The owner chose to deploy with them now, from the digests recorded above.
    * To build the images (`kolla-build` from the pinned commit, in CI, pushed to a registry
      of akasha's, signed) is open question B17, for a later phase.
    * Production teams build their own: they then decide when a fix arrives and can prove
      where an image comes from.
  * **The deployment host's sudo.** The precheck "Check if ansible user can do passwordless
    sudo" runs on every host of the inventory, `localhost` (the bastion) included. `akasha`
    has no sudo, by design (ADR-0040).
    * A deployment does not run on `localhost`: no play of `site.yml` targets the group
      `deployment` (VERIFIED). The only tasks that run `become` there are those of
      `validate-config`, when it logs an error (INFERRED: none missed).
    * The owner chose `--limit baremetal` for `prechecks`, and keeps `akasha` without sudo.
* 2026-12-07: the nodes have a host firewall since
  [ADR-0065](0065-openstack-node-firewall.md) (open question B18): Docker still adds no rule,
  and akasha's table sits next to Docker's empty `ip6` tables.

## More Information

* Kolla-Ansible's source at the pinned commit:
  * `ansible/group_vars/all/*.yml`;
  * `roles/neutron/templates/ml2_conf.ini.j2` (`max_header_size = 38`);
  * `roles/mariadb/tasks/config.yml`;
  * `roles/neutron/tasks/config.yml` (override paths);
  * `post-deploy.yml`.
* ansible-collection-kolla at `25c561e`: `roles/baremetal`, `roles/docker` (`repo-Debian.yml`:
  the pin covers `docker_apt_package` only).
* Neutron `stable/2026.1`: `plugins/ml2/drivers/type_tunnel.py` (`get_mtu`),
  `type_geneve.py`, `type_flat.py`, `helpers.py`.
* Docker's repository for Debian 13: https://download.docker.com/linux/debian/dists/trixie/
  (Packages, and the `Last-Modified` of each `.deb`).
* Research: [research/03](../research/03-kolla-2026.1-findings.md) (tuning values, memory
  references).
* Related: ADR-0006, ADR-0022, ADR-0030, ADR-0041, ADR-0052, ADR-0053.
