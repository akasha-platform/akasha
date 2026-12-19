---
status: accepted
date: 2026-12-07
decision-makers: dhuy21
---

# L2: the OpenStack resources the Kubernetes cluster runs in

## Context and Problem Statement

P2 left an empty cloud: only Keystone's `admin` user and project, Nova's default quotas
(10 instances, 20 vCPUs, 50 GiB of RAM per project), no network, image or flavor (the smoke
tests delete theirs). P4 runs K3s on Nova: one server, two workers and a CI node, with the
cluster's cloud provider (load balancers through Octavia) and Cinder's CSI driver (architecture
overview §5). P3 creates what P4 needs, with OpenTofu, as layer L2 (ADR-0007,
ADR-0032).

Constraints:
* Nova may place 5 239 MiB of guest RAM on each compute (ADR-0055), about **10.2 GiB** in all,
  below the 10.5–12 GB first planned for the cluster (open question B1).
* Each compute has 6 pinned vCPUs (ADR-0041), shown by Nova as 24 (allocation ratio 4.0), and
  98 GiB of local disk for instances.
* Cinder's LVM back end runs a thin pool of 114 GiB and lets volumes add up to 20 times it
  (`max_over_subscription_ratio` 20.0, open question B19): a full pool fails every volume's
  writes at once.
* Only `admin` logs in to Horizon (open question C5).
* K3s' default pod and service networks are `10.42.0.0/16` and `10.43.0.0/16`; the lab uses
  `10.10.0.0/24`, `10.20.0.0/24`, `10.30.0.0/24` and `10.255.255.0/24`.

## Decision Drivers

* Least privilege: no software and no daily use with the cloud's `admin`.
* Quotas that fail early and clearly, before Nova's "No valid host".
* Nothing that can fill a storage pool silently.
* One operating system to patch and understand across the lab.

## Considered Options

The owner chose among options on 2026-12-07, by topic:
* **Projects**: one domain and one project · plus a sandbox project · the `admin` project.
* **The owner's daily user**: a member of the project · a reader · keep `admin`.
* **Credentials of software**: a service user and an application credential each · one shared
  service user · created in P4.
* **Quotas**: close to the real capacity · Nova's and Cinder's defaults.
* **Network**: a shared external network, one project network and a router with SNAT.
* **Image**: Debian 13 genericcloud · Ubuntu 24.04.
* **Flavors**: created now, fitting about 10 GiB · decided in P4.
* **Cinder (B19)**: thin with an over-subscription ratio of 1.0 and a quota · thick · as is.

## Decision Outcome

Chosen by the owner on 2026-12-07 (the first option of each topic above). P3 creates, in the
stack `infra/opentofu/live/l2-openstack-resources` applied by the owner from the laptop until CI
applies it (ADR-0032 Updates):

* **Identity**
  * Domain `akasha`, project `k8s`.
  * The owner's user (in `akasha`), role `member` on `k8s`: Horizon day to day; `admin` stays
    for the cloud's own administration (answers C5).
  * Service users `k3s-cloud` (the cluster's cloud provider and CSI driver, P4) and `tofu-l3`
    (the L3 stack, P4), each with the least roles their work needs on `k8s` and one application
    credential. Where their secrets and the owner's password are kept (OpenBao) is decided in
    step 3c.
* **Quotas of `k8s`** (the flavors below fit them):

  | Resource | Quota | Why |
  |---|---|---|
  | Instances | 6 | 4 planned, 2 spare for a rebuild |
  | vCPUs | 12 | 4 × 2, room for a rebuild |
  | RAM | 10 240 MiB | the four flavors; Nova can place 10 478 MiB |
  | Volumes / snapshots | 10 / 10 | the cluster's persistent volumes |
  | Volume GiB | 100 | below the 114 GiB thin pool |
  | Floating IPs | 4 | the ingress' load balancer, spare |
  | Load balancers | 3 | Octavia, OVN provider |
  | Networks / routers | 2 / 1 | `k8s-net`, spare |

* **Network**
  * `ext`: external, shared, flat on `physnet1`, `10.20.0.0/24`, gateway `10.20.0.1` (the lab's
    router), floating IPs `.100`–`.250`, no DHCP; owned by `admin`.
  * `k8s-net`: the project's network, `192.168.10.0/24`, DHCP, DNS `10.20.0.1`, MTU 1500
    (ADR-0054).
  * `k8s-router`: from `k8s-net` to `ext`, SNAT on. Security groups belong to the VMs (L3, P4).
  * Instances do not reach the APIs yet: the lab's router does not route `ext` to `mgmt`
    (ADR-0065); P4 opens it when the cluster's cloud provider needs it.
* **Image**: Debian 13 genericcloud, a dated build pinned with its SHA512 from Debian's
  `SHA512SUMS`, as for the lab's VMs; shared with `k8s`.
* **Flavors**, private to `k8s`:

  | Flavor | vCPUs | RAM | Disk |
  |---|---|---|---|
  | `k3s.server` | 2 | 2 048 MiB | 20 GiB |
  | `k3s.worker` | 2 | 3 072 MiB | 20 GiB |
  | `k3s.ci` | 2 | 2 048 MiB | 30 GiB |

  One server, two workers and one CI node take 10 240 MiB, below the RAM gate of ADR-0061. P4
  measures and resizes them if needed (B1).
* **Cinder (answers B19)**: the thin pool stays; `max_over_subscription_ratio = 1.0` (a Kolla
  setting, `reconfigure -t cinder`), so the volumes never add up to more than the pool, and the
  quota keeps 14 GiB free for the pool's metadata and snapshots. An alert on the pool's fill is
  left to the monitoring work.

### Consequences

* Good, because the cluster and its software never hold the cloud's `admin`; each credential
  can be revoked alone.
* Good, because a request beyond the quotas fails at once with a quota error.
* Good, because a volume can no longer be promised more space than the pool has.
* Bad, because the flavors leave the cluster smaller than first planned (2 GiB for the server,
  3 GiB per worker): P4 may need the cut-downs of B1.
* Bad, because the shared external network and the flavors are global objects that the L2
  stack applies as `admin`.
* Bad, because changing `max_over_subscription_ratio` is a change of L1 (a Kolla reconfigure),
  made inside P3.

### Confirmation

* `tofu plan` shows the resources above; a second plan after the apply shows no change.
* As the owner's user: Horizon shows `k8s` and its quotas, and cannot see `admin`'s project.
* As `tofu-l3`'s application credential: an instance of `k3s.server` boots on `k8s-net` from the
  Debian image, gets a floating IP and answers SSH from the bastion; it is deleted afterwards.
* A volume bigger than the quota is refused; Cinder's scheduler reports the pool with a ratio
  of 1.0.

## More Information

* Nova quotas: https://docs.openstack.org/nova/latest/admin/quotas.html
* Keystone application credentials:
  https://docs.openstack.org/keystone/latest/user/application_credentials.html
* Cinder over-subscription in thin provisioning:
  https://docs.openstack.org/cinder/latest/admin/over-subscription.html
* K3s networking defaults: https://docs.k3s.io/networking/basic-network-options
* Related: ADR-0007, ADR-0032, ADR-0041, ADR-0054, ADR-0055, ADR-0061, ADR-0065;
  open questions B1, B19, C5.

## Updates
* 2026-12-08 (P3 step 3c, owner's choices; [ADR-0067](0067-l2-state-bucket-encryption-and-credentials.md)
  for the state and `tofu-l2`):
  * **Roles on `k8s`**: `dhuy21` (the owner's daily user) and `k3s-cloud` get `member` and
    `load-balancer_member`, `tofu-l3` gets `member`. Octavia asks for `load-balancer_member` to
    read and write load balancers, and for `member` too under oslo.policy's new defaults
    (Octavia's policy documentation, 2026.1); Kolla creates the `load-balancer_*` roles.
  * **No password in the stack**: the users are created without one. The owner sets
    `dhuy21`'s once from the bastion (`openstack user set --password-prompt`).
  * **The application credentials of `k3s-cloud` and `tofu-l3` come in P4**, when their
    consumers exist: Keystone lets a user create only its own credential, so the stack (as
    `tofu-l2`) cannot; a script like `infra/scripts/tofu_l2_credential.py` creates each one
    and writes it to OpenBao. The Confirmation's test VM therefore runs as `dhuy21`.
  * **The image** is uploaded from the laptop's cache, the file pinned and checked for L0
    (`images.json`, `scripts/fetch_image.py`), with the same SHA-512 precondition; it is
    shared with `k8s` and accepted for it by the admin. Superseded by ADR-0072: the image is
    uploaded by `fetch_image.py --upload` and the stack only looks it up.
  * **`ext` is external, not shared**: external is enough for a router's gateway and
    floating IPs in any project; shared would also let a project plug a VM straight into
    `ext`, past its router and security groups, which nothing needs.
  * The stack is `infra/opentofu/live/l2-openstack-resources`, provider
    `terraform-provider-openstack/openstack` 3.5.1 (signed); runbook `opentofu-l2.md`.
* 2026-12-08 (step 3c-2 done, B19 applied; PR #168): before, the pool `os-ctl01@lvm-1#lvm-1`
  was thin, 114 GB, `max_over_subscription_ratio` 20.0, nothing provisioned, no volume.
  `reconfigure -t cinder` (failed=0) rendered `max_over_subscription_ratio = 1.0` into
  `cinder-volume`'s `cinder.conf` only and restarted `cinder_volume`; `cinder_api` restarted
  too, for a changed uWSGI file (a drift since Kolla's bump, step 8a). A minute later the
  scheduler saw the pool with the ratio 1.0, thin, 114 GB free; both Cinder services up; the
  lab's health checks all passed.
* 2026-12-08 (step 3c-3 done, the first apply from the laptop; runbook `opentofu-l2.md`):
  * The plan held the 28 resources expected. The apply created 27 of them, then stopped while
    waiting for the image: Glance's public endpoint answered HTTP 503 once (`glance_api` did
    not restart, no OOM, ctl01 had about 1.7 GiB available; the cause is not established,
    INFERRED a health check of HAProxy timing out while Glance hashed the upload).
  * The image was `active` in Glance with the pinned size, and the SHA-512 that Glance
    computed itself (`os_hash_value`) equalled the pinned one: `tofu untaint` kept it instead
    of uploading it again. The next apply added the image's access for `k8s` and recorded the
    provider's local `image_cache_path`; the following plan showed no change.
  * The state object holds only `encrypted_data`, `encryption_version`, `lineage`, `meta`
    (`tofu-l2`) and `serial`; two off-AWS copies were made and the laptop backed up with
    restic. The owner set `dhuy21`'s password from the bastion.
* 2026-12-08 (step 3c-4, the Confirmation; the CLI part as `dhuy21`, from the bastion with its
  password, no admin credential):
  * `dhuy21` logs in to `k8s` and sees only that project, the three `k3s.*` flavors, the
    Debian image, the networks `ext` and `k8s-net`; the project's quotas read 6 instances, 12
    vCPUs, 10 240 MiB, 10 volumes, 100 GiB, 2 networks, 1 router.
  * A `k3s.server` VM from the Debian image on `k8s-net` (`192.168.10.4`) became ACTIVE, got a
    floating IP of `ext` (`10.20.0.160`) and answered SSH from the bastion about 10 s later,
    through a security group open to the bastion only: Debian 13, 2 vCPUs, 1 974 MiB, a 20 GB
    root disk; through the router's SNAT it resolved `deb.debian.org` and fetched it over HTTPS
    (200). A 101 GiB volume was refused (`VolumeSizeExceedsAvailableQuota`, quota 100G). All of
    it was deleted (0 servers, floating IPs, volumes left).
  * **Horizon could not log `dhuy21` in**: Kolla's `horizon_keystone_multidomain` is false by
    default, so Horizon's login has no domain field and uses `Default` (missed in step 3a). The
    owner chose to turn multi-domain on with a drop-down of `Default` and `akasha`
    (`globals.d/30-services.yml`, `reconfigure -t horizon`, ADR-0061 Updates); the Horizon part
    of the Confirmation follows it.
* 2026-12-08 (step 3c-4 done, **the Confirmation holds**; P3 step 3c done): after
  `reconfigure -t horizon` (only Horizon restarted; the rendered settings hold
  `MULTIDOMAIN_SUPPORT` and `DOMAIN_DROPDOWN` True and the choices `Default` and `akasha`),
  Horizon's login offers the domain drop-down. As `dhuy21` in `akasha` it opens `akasha • k8s`
  with the quotas above (instances 0/6, vCPUs 0/12, RAM 10 GB, volumes 0/10, 100 GB, floating
  IPs 0/4, networks 1/2, routers 1/1) and no Admin panel; `admin` still logs in through
  `Default`; the lab's health checks all passed. Every point of the Confirmation is now met:
  the second plan empty (3c-3), the daily user's view, a test VM with a floating IP and SSH
  (as `dhuy21` instead of `tofu-l3`, whose credential comes in P4), a volume beyond the quota
  refused, the pool's ratio 1.0 (3c-2).
* 2026-12-10 (P3 step 3d-6a, [ADR-0072](0072-ci-agent-main-plans-applies-and-drift.md)): the
  Debian image leaves the resources L2 applies. The image's `name` is updated in place in the
  provider 3.5.1, so a new build would have renamed the old image; and the CI runner, which
  will apply L2, has neither the file nor the Internet. `scripts/fetch_image.py` uploads it
  from the laptop after checking its SHA-512; L2 looks it up by name and `os_hash_value`, and a
  `removed` block takes the current image out of the state without deleting it (step 3d-6b).
* 2026-12-18 (P4 step 4b, plan approved by the owner): **the cluster's credentials and its path to
  the APIs.**
  * `infra/scripts/k8s_credential.py` creates the application credentials of `tofu-l3` and
    `k3s-cloud`, as `tofu_l2_credential.py` did for `tofu-l2`: the admin sets a random password,
    kept nowhere, the script logs in as the user, and the secret goes straight to OpenBao
    (`kv/openstack/<user>`). They hold the user's roles on `k8s` and cannot create others. No
    expiry: looser than the usual rotation; replacing one is in the runbook `opentofu-l3.md`.
  * The router and `os-ctl01` let `10.20.0.0/24` reach `10.10.0.101` on 5000, 8774, 8776, 9696
    and 9876 only: the services that cloud-provider-openstack 1.37.1 calls (VERIFIED in its
    source). The whole range, since an instance's source is its floating IP or the project
    router's address, both given by Neutron; only instances have addresses there. Pods share
    that path; without a credential they get nothing from it, and P5 restricts them.
  * OpenBao gets the policy `tofu-l3-state`: the L3 state has its own Transit key.
* 2026-12-19 (P4 step 4b done on the lab):
  * Both application credentials log in on `k8s` with their user's roles only (`reader` too,
    implied by `member`); listing the cloud's users answers 403.
  * A token with `tofu-l3-state` gets a data key of `tofu-l3`; it is refused `tofu-l2` and
    `kv/openstack/k3s-cloud`.
  * From the router, with its address on `ext` as the source: the five ports were closed while
    only the router's rules were loaded, open once `os-ctl01` had its own; 443, 6080, 9292 and
    22 stay closed. `lab-health.sh` passed. The router's own rule is tested by the cluster's VMs
    in step 4c: no machine on `ext` exists before.
