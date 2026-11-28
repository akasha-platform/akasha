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
