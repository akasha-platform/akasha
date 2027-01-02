# Roadmap

Work proceeds **one étape at a time**; each étape is planned, approved, executed,
verified and validated before the next one starts. Open items and pending tests are
tracked in [open-questions.md](open-questions.md).

Legend: ✅ done · 🔄 in progress · ⏳ planned

## Definition of Done (every étape / phase)

- Change merged through a reviewed pull request (squash merge).
- ADR added or superseded when the design changes; architecture overview and README updated.
- Runbook written for every new failure mode; verification steps recorded.
- No secret or sensitive address committed (see `CLAUDE.md`).

Phase-specific completion criteria are listed with each phase below.

## P0 — Repository foundations (laptop + GitHub only)

| Étape | Scope | Status |
|---|---|---|
| 1 | GitHub org `akasha-platform`, transfer `akasha`, create `akasha-gitops`, org Actions policy (SHA pinning, read-only token, fork-PR approval), org 2FA with secure methods only | ✅ 2026-11-08 |
| 2 | Durable record of all decisions: `CLAUDE.md`, roadmap, architecture overview, ADRs, research notes; audit against the design conversation (PR #1, PR #2) | ✅ 2026-11-09 |
| 3 | Tag the TD2 baseline (`td2-final`), remove it from the tree, new directory skeleton (`infra/opentofu/`, ADR-0021), README, Apache-2.0 LICENSE, SECURITY.md, `.gitignore`; repository security settings (secret scanning, push protection, squash-only) | ✅ 2026-11-09 |
| 4 | Pinned and verified local toolchain: mise + `mise.lock`, uv + `uv.lock` (ADR-0022, `docs/development.md`) | ✅ 2026-11-09 |
| 5 | pre-commit hooks and lint CI on GitHub-hosted runners, one shared check list (ADR-0023) | ✅ 2026-11-10 (PR #8) |
| 6 | Renovate (Mend-hosted app, 6-day cooldown), Dependabot alerts only, explicit allow-list of actions (ADR-0024) | ✅ 2026-11-11 |
| 7 | SSH commit signing, rulesets protecting `main` (ADR-0025); drop the `admin:org` scope from the local `gh` token | ✅ 2026-11-11 |

Done when: an empty PR passes every check; actions are SHA-pinned; `main` is protected.
**P0 done on 2026-11-11.**

## P1 — L0 host (`insa`)

1. ✅ 2026-11-11 **Inventory and back up the current state.** Only `linux2024` (Proxmox) is
   left in libvirt; the two other VMs were deleted by the owner and no disk file remains.
   Inside Proxmox: OPNsense (100), DevStack (7001), DevStack template (7000), Debian template
   (105) and an old vzdump of a VM 102 (kept). The OPNsense `config.xml` (3 filter rules, near
   default) is copied to a private location outside the repository.
2. ✅ 2026-11-11 **Power off the Proxmox VM and keep it** (ADR-0005): guests and `linux2024`
   shut down cleanly, autostart disabled; host RAM available went from ~6 GiB to 28 GiB.
3. ✅ 2026-11-13 **Partition the free NVMe space and create LVM** (ADR-0009) with Ansible
   (ADR-0026): `nvme0n1p4` → `vg_akasha` → `lv_images` 320 GiB XFS on
   `/var/lib/libvirt/akasha` + `lv_cinder` 120 GiB raw, ~37 GiB free; role `host_storage`
   idempotent; activation and mount checked after a reboot. Host upgraded to Debian 13.7
   (runbook `host-upgrade.md`).
4. ✅ 2026-11-17 Host bridges and nftables (campus LAN drop rule), Tailscale subnet routing,
   in four steps: 4a bridges + forwarding + libvirt backend, 4b nftables, 4c Tailscale, 4d
   lab-range drop rule.
   * 4a ✅ 2026-11-14: role `host_network` (ADR-0008): `br-transit`, `br-mgmt`, `br-tun`
     (MTU 9000), `br-ext` owned by ifupdown and unmanaged by NetworkManager, IPv4 forwarding,
     libvirt nftables backend, `default` network stopped; idempotent.
   * 4b ✅ 2026-11-16: role `host_firewall` (ADR-0008, ADR-0027): table `inet akasha` scoped to
     the lab bridges, lab → public Internet only (private ranges and the campus's public prefix
     blocked), NAT on the uplink, only `br-transit` routes; host traffic unchanged; checked with
     fake lab VMs.
   * 4c ✅ 2026-11-17: `insa` advertises 10.10.0.0/24 and 10.20.0.0/24 (approved by hand, SNAT
     on); the tailnet policy lets only the owner's laptop reach them, the owner's devices still
     reach each other; checked with a fake lab router (runbook `host-tailscale.md`).
   * 4d ✅ 2026-11-17 (follow-up of the 4c review): role `host_firewall` drops routed packets to
     a lab range that would leave through any interface other than `br-transit` (e.g. tailnet
     packets to the lab when the `br-transit` routes are missing would otherwise reach the
     campus network); checked with a dummy interface, regressions of 4b and 4c pass.
5. Memory headroom and host monitoring (ADR-0016), reordered by the owner on 2026-11-17:
   * 5a ✅ 2026-11-17: read-only host checks (kernel features, KSM and zswap off, swappiness
     60, swap unused, memory pressure near zero, `machine.slice` without limits, libvirtd
     socket-activated, no hook, no exporter).
   * The akasha-only parts (free page reporting, headless VMs, a `machine-akasha.slice` for the
     lab's VMs) are built in step 6.
   * The host-wide parts (KSM, zswap, swappiness, OOM order, `MemoryLow=`) are decided one by
     one after the step-6 RAM gate, from measurements.
   * Host monitoring (node-exporter) waits until a Prometheus exists (P5); until then
     measurements are read-only commands over SSH.
6. ✅ 2026-11-24 OpenTofu L0 (applied from the laptop; state in a dedicated AWS S3 bucket, ADR-0031),
   in four steps:
   * 6a ✅ 2026-11-20: stack skeleton `infra/opentofu/live/l0-host` (OpenTofu 1.13.9, provider
     libvirt 0.9.9 with hashes checked against its signed release), partial S3 backend, state
     and plans encrypted (pbkdf2 chained to the passphrase in GNOME Keyring); empty apply,
     encrypted object checked in S3, lock checked, off-AWS copy (runbook `opentofu-l0.md`).
   * 6b: VM module (headless, sizes in MiB, free page reporting, cloud-init without secrets,
     `ignore_changes` of open question A23), Debian 13 base image, the edge router VM and its
     Ansible role (ADR-0028, ADR-0029):
     * 6b-1 ✅ 2026-11-22: module `libvirt-vm`, pool `akasha`, checked Debian 13 base image and
       the router VM (ADR-0033, ADR-0034); boots, reachable by SSH through the tailnet, host
       key checked against the serial console, forwarding off, second plan empty, A23 drill
       passed.
     * 6b-2 ✅ 2026-11-22: Ansible reaches the lab VMs by their `br-mgmt` address without `-K`;
       role `vm_base` (image defaults checked, console-only password, SSH keys only and no
       root) applied to the router, second run `changed=0`, console login checked (ADR-0035).
     * 6b-3a ✅ 2026-11-23: the router's DNS (role `router_dns`: Unbound on the lab
       addresses only, zone `akasha.internal` with reverse records, forwarding to Google and
       Cloudflare, DNSSEC validated locally) and time (role `router_time`: chrony over NTP in
       place of timesyncd, serving the lab ranges, ADR-0036); every check passed, second run
       `changed=0`, router 0.8 ms from NTP time, +14 MiB used.
     * 6b-3b ✅ 2026-11-23: role `router_firewall` (ADR-0037).
       * nftables with default drop, loaded commit confirmed; forwarding on only through a unit
         that requires the firewall.
       * Independent review: 2 blockers fixed before running.
       * Second run `changed=0`.
       * Fake clients on `br-mgmt` and `br-ext`: 14/14 cases as expected, spoofed source
         dropped, drops logged.
     * 6b-4 ✅ 2026-11-24: reboot test, memory measurement and rebuild of the router.
       * **Boot order.** Rules were in place about 3 s before networkd, and forwarding came on
         after them. A boot with a broken firewall file left forwarding off, and the role
         recovered it.
       * **Memory.** The guest used 102 MiB of 464 MiB. The host keeps about 532 MiB for it,
         because free page reporting returns nothing (A24).
       * **Rebuild from zero.** Through the runbook, after an independent review: the new
         router is byte-identical to the old one, except its kernel.
   * 6c: bastion and core, split by the owner on 2026-11-24:
     * 6c-1 ✅ 2026-11-24: the two VMs and their common base: OpenTofu, with core's data disk
       outliving the VM (ADR-0038); Ansible roles `lab_client` (router as gateway, DNS and
       only time source, ptp_kvm read by the checks only), `vm_data_disk`, `vm_swap`.
       * Independent review: 2 blockers and 4 should-fix findings fixed before running.
       * Both playbooks passed every check, and second runs reported `changed=0`.
       * The rebuild of `core` kept its data disk: same marker, UUID and creation time.
     * 6c-2 ✅ 2026-11-24: core: OpenBao 2.7.3 (pinned package, Raft on `/srv`, localhost
       only, uninitialised and sealed, ADR-0039), installed under a cooldown exception
       granted by the owner for this security release. A host firewall (role `vm_firewall`,
       through the shared commit-confirmed role `nft_commit`) accepts SSH from the bastion
       and the tailnet only.
       * The router reported `changed=0` after the refactor.
       * Second runs reported `changed=0`.
       * From the bastion, port 8200 is dropped and logged.

       versitygw is deferred until OpenBao can serve it a certificate and P4 needs it.
     * 6c-3 ✅ 2026-11-24: bastion: toolchain for the unprivileged user `akasha` (mise pinned
       from GitHub, the repository at one commit over HTTPS, `mise install`,
       `uv sync --locked`, the pinned collections; ADR-0040) and a host firewall.
       * Independent review: 2 blockers fixed before running.
       * Second run `changed=0`; the same tool versions as the laptop; no sudo for `akasha`.

       kolla-ansible joins `uv.lock` in P2 (open question B5); SSH from the bastion to the
       other VMs is decided in P2.
   * 6d: OpenStack controller and computes, split by the owner on 2026-11-24 (A24 answered
     first: free page reporting returns little, ADR-0016 Updates):
     * 6d-1 ✅ 2026-11-24: the three node VMs (ADR-0041): 1:1 sibling P-core pinning with
       `threads=2`, three NICs, `lv_cinder` attached raw to the controller; `vm_base`,
       `lab_client` and the read-only checks of role `os_node`.
       * Independent review: no blocker; its findings fixed before running.
       * Plan: 12 added, second plan empty.
       * Every node check passed, second run `changed=0`; nested virtualisation is available
         on the computes.
     * 6d-2 ✅ 2026-11-24: the RAM gate (ADR-0030 Updates) **passed**.
       * With the three OpenStack nodes holding all their memory at once, `insa` kept at
         least 3.56 GiB available, no swap-in.
       * The formula with the measured QEMU overhead gives 3.54 GiB.
       * The measurement was short, by the owner's choice: nobody uses the desktop.
7. ✅ 2026-11-27 OpenBao initialisation, its certificates, off-site backups and host checks,
   split by the owner on 2026-11-24 (Shamir: 3 shares, threshold 2):
   * 7a ✅ 2026-11-24: Renovate proposes new OpenBao and mise releases (B16, ADR-0042).
   * 7b ✅ 2026-11-25: OOM order of the lab VMs on the host (A15, ADR-0043).
     * Second run `changed=0`; the OOM scores rise from the router (873) to os-cmp02 (1346).
     * A value reset by hand came back within 35 s, with one journal line and no systemd
       "Started/Finished" line.
   * 7c: split by the owner on 2026-11-25. Storage: age files in `~/akasha-private`; the
     copy off the laptop comes with 7e.
     * 7c-1 ✅ 2026-11-25: offline root CA (ADR-0044): ECDSA P-384, 10 years, name
       constraints `akasha.internal`, `cluster.local`, `10.0.0.0/8`; key encrypted with age,
       made with swap off.
     * 7c-2 ✅ 2026-11-26: OpenBao initialised by hand (ADR-0045; A14: self-init needs
       auto-unseal, ADR-0011 Updates): 3 shares / threshold 2 piped straight into age files,
       audit log on the data disk, userpass `admin`, root token revoked. Independent review:
       2 blockers fixed before running. Every share unsealed; role `changed=0`.
   * 7d: split by the owner on 2026-11-26.
     * 7d-1 ✅ 2026-11-26: OpenBao's intermediate CA, configured with OpenTofu (ADR-0046):
       `hashicorp/vault` 5.13.0 through an SSH tunnel, state in the L0 bucket under its own
       key and passphrase, P-384 key inside OpenBao signed offline by the root (5 years),
       role `server` limited to akasha.internal and 10.0.0.0/8; a second plan was empty.
     * 7d-2 ✅ 2026-11-26: OpenBao's TLS 1.3 listener on 10.10.0.12:8200 with a certificate
       from its own PKI (on the data disk), port 8200 for the bastion only, the root CA in
       the trust stores of the bastion and `core` (role `lab_trust`), the admin bound to
       127.0.0.1, break-glass `generate-root` on loopback (ADR-0047). Independent review:
       no blocker; three design points decided by the owner.
   * 7e: split by the owner on 2026-11-26.
     * 7e-1 ✅ 2026-11-27: restic to AWS S3 with Object Lock (A13 answered, ADR-0048): bucket in
       compliance mode for 90 days, append-only user `akasha-backup`, `~/akasha-private`
       backed up and restored identically, password from paper checked, lock refused the
       backup user and the admin alike. Independent review: one blocker fixed before
       anything was created.
     * 7e-2 ✅ 2026-11-27: OpenBao's Raft snapshots from `core`, daily, to their own repository
       (ADR-0049): AppRole `core-backup` (snapshot only, loopback), append-only access key of
       `akasha-backup-core`, pinned restic 0.20.0 under a sandboxed timer; first snapshot
       restored complete from the laptop; a full restore into a fresh OpenBao was tested in a
       container.

8. ✅ 2026-11-27 P1's open questions closed:
   * C7, C8 and A20 (PR #83);
   * A23, the L0 state-loss drill (PR #84);
   * B9, and A18 narrowed to P2 (PR #85);
   * A17, the first reboot of `insa` with the lab in place;
   * C6, the reboot policy (PRs #86, #88; ADR-0008 and ADR-0027 Updates).

Done when: the L0 stack rebuilds from zero, lab traffic cannot reach the campus LAN, the
laptop reaches the lab only through Tailscale.
**P1 done on 2026-11-27.**

## P2 — L1 OpenStack (Kolla-Ansible 2026.1)

Kolla configuration as code (pinned kolla-ansible), passwords from OpenBao KV v2
(`kolla-readpwd` acceptance test), TLS from the OpenBao PKI, deploy 1 controller + 2 computes
(3 OVN gateway chassis), **measure real memory overhead**, cold-boot test of single-node Galera
(`virsh destroy`), backups (`mariadb-backup`), boot-order unit and post-boot health check.

Done when: `openstack` CLI smoke tests pass, cold boot recovers by the runbook, measured
`reserved_host_memory_mb` is set.

Split by the owner on 2026-11-27 into eight steps, one pull request each:
1. ✅ SSH from the bastion to the nodes with 8-hour certificates from OpenBao's SSH CA
   (ADR-0050): the operator's userpass login from the bastion only, the CA trusted by the nodes,
   their host keys copied from the laptop. Applied and checked on 2026-11-28.
2. ✅ Kolla's toolchain (ADR-0051): kolla-ansible at a `stable/2026.1` commit in the
   dependency group `kolla` (Python 3.14), its own pinned collections, configuration skeleton
   and V1b inventory; installed on the bastion and checked on 2026-11-28. Before step 8: bump
   to the commit with "Fix MariaDB cluster recovery" (past the cooldown on 2026-12-03).
3. ✅ Kolla's passwords in OpenBao KV v2 (ADR-0052, A5), copied to a tmpfs without swap on the
   bastion only for a run; generated once and checked with `gather-facts` on 2026-11-28.
4. ✅ TLS of the APIs from OpenBao's PKI on two VIPs, `api-int` and `api` (ADR-0053, B4); with
   MariaDB's TLS through ProxySQL. Applied and checked on 2026-11-28; HTTPS itself is checked
   at step 5.
5. ✅ Deployment of the core services without Octavia; tenant MTU (B2); smoke tests
   (ADR-0054). Deployed on 2026-11-29; the checks of ADR-0053 and the CirrOS smoke test passed
   the same day.
6. ✅ Real memory use (A2) and `reserved_host_memory_mb` (ADR-0055).
   Split by the owner on 2026-11-29: 6a measurement, 6b ADR-0055, 6c code, 6d `reconfigure`
   and a second measurement, 6e documentation; all done the same day. Nova may place 5239 MiB
   of instances on each compute; about 1.3 GiB is left on `os-ctl01` for step 7.
7. ✅ Octavia (OVN provider) and Kolla's Prometheus, if the measured RAM allows; A18; the
   external watcher at the owner's home (open question B20).
   Split by the owner on 2026-11-29: 7a A18, 7b Kolla's Prometheus, 7c Octavia, 7d the external
   watcher, 7e measurement, Horizon and documentation. On 2026-11-30 the owner widened 7d to
   the home laptop (B20): its preparation, then Prometheus' server and Alertmanager moved there
   from `os-ctl01`, then the external watcher. A compute's own memory use stays at or
   below 1950 MiB once the exporters run, or the owner decides first.
   * 7a ✅ 2026-11-29: OVN's DHCP gives instances the router as NTP server; a Debian 13
     instance synchronised to it (ADR-0036 Implementation).
   * 7b ✅ 2026-11-30: Kolla's Prometheus, Alertmanager on the internal VIP only (ADR-0056).
     Lowest `MemAvailable` on `os-ctl01` 1836 MiB; each compute's own use about 1950 MiB,
     accepted by the owner; cAdvisor without its disk metrics. About 0.8 GiB is left on
     `os-ctl01` for 7c, against 550 to 750 MiB estimated for Octavia.
   * 7c ✅ 2026-11-30: Octavia with the OVN provider, Kolla's five containers (ADR-0057); a load
     balancer between two instances spread connections and dropped a stopped member. Octavia
     holds about 704 MiB; about 230 MiB is left above `os-ctl01`'s floor until 7d moves the
     monitoring to the home laptop.
   * 7d-0 ✅ 2026-12-03: the home laptop prepared (ADR-0058):
     * tagged `tag:akasha-home`, reached over SSH from the work laptop only;
     * Docker, its data and `/opt/homelab` removed;
     * the role `home_base`: lid, Wi-Fi power saving, sshd, printing/mDNS/modem packages
       purged, and the table `inet akasha` loaded commit confirmed next to Tailscale's rules
       (`nft_commit`'s new table scope).

   * 7d-2 ✅ 2026-12-04: Prometheus' server and Alertmanager on the home laptop (ADR-0059):
     * the role `home_monitoring`: pinned upstream releases, hardened units on 127.0.0.1 only;
       the 35 targets up, `Watchdog` only;
     * the tailnet grants each exporter's port to the home node, and nothing else;
     * Kolla's server and Alertmanager turned off and removed; HAProxy reloaded without
       dropping the VIP. About 105 MiB came back on `os-ctl01`, not the 0.75 GiB estimated;
     * the home link dropped twice in the first night: `LabUnreachable` fired, the metrics of
       those minutes are missing (open question B21).
   * 7d-1 ✅ 2026-12-04: alerts, probes and the external watcher (ADR-0060; B20 (1), C3):
     * Alertmanager posts to a channel of the owner's private Discord server;
     * `Watchdog` pings a healthchecks.io check every 5 minutes, which posts "down" to the same
       channel after 20 minutes without a ping. Tested: "down", then "up";
     * the blackbox exporter on the home node probes `insa` by ICMP over the tailnet;
     * new rules on `insa`, the APIs, their certificates and the home node, with a test of each;
     * OpenBao is not probed: `core`'s firewall admits the bastion only (open question B22).

   * 7e ✅ 2026-12-04: measurement, Horizon and documentation:
     * 7e-1: over 17.8 hours, the lowest `MemAvailable` was 1201 MiB on `os-ctl01`, about
       177 MiB above its floor, with `mariadb` still growing; each compute's own use stayed
       below 1970 MiB. `LabUnreachable` fired once and inhibited the lab's `TargetDown`, as
       designed;
     * 7e-2: Horizon would take the controller below its floor. The owner chose to keep 2 GiB
       of `insa` free instead of 3 and to give the difference to `os-ctl01` (9 GiB), with
       Horizon on, applied in step 8 (ADR-0061).
8. ✅ 2026-12-07 Operations: cold boot (A1) and `mariadb-recovery`, boot order and health check,
   scheduled `mariadb-backup` copied off-site. `os-ctl01` gets 9 GiB and Horizon is turned on,
   at the controller's first cold start (ADR-0061).
   Split by the owner on 2026-12-05: 8a kolla-ansible bumped to the head of `stable/2026.1`
   (`67b91cb`, the cooldown waived by the owner, ADR-0051 Updates), 8b the daily MariaDB backup off-site (ADR-0062), 8c the cold
   boot of the six VMs (a clean shutdown with the new memory, then a `virsh destroy`), 8d
   Horizon, 8e a start script and a health check (the VMs are still started by hand,
   ADR-0033), 8f documentation.
   * 8a ✅ 2026-12-05: kolla-ansible at `67b91cb` (ADR-0051 Updates);
   * 8b ✅ 2026-12-06: daily `mariadb-backup` to S3 with restic, restore test passed (ADR-0062);
   * 8c ✅ 2026-12-06: `os-ctl01` at 9 GiB; Kolla's sysctls in `/etc/sysctl.d` (ADR-0063); after
     a `virsh destroy` of the six VMs Galera came back alone, no `mariadb-recovery` (A1 answered,
     ADR-0004 Updates); the RAM gate of `insa` passed with every VM at its allocation
     (ADR-0061 Updates);
   * 8d ✅ 2026-12-07: Horizon on; `os-ctl01` kept about 1.5 GiB available (ADR-0061 Updates);
   * 8e ✅ 2026-12-07: `infra/scripts/lab-start.sh` and `infra/scripts/lab-health.sh`, tested
     with a clean stop and start of the lab; the boot stays manual (ADR-0033 Updates);
   * 8f ✅ 2026-12-07: runbooks and ADRs brought in line with what ran.

**P2 done on 2026-12-07.**

## P3 — L2 OpenStack resources

Domains, projects, users, application credentials, quotas, networks, images, flavors — all
with OpenTofu (OpenTofu `openbao` key-provider acceptance test).

Split by the owner on 2026-12-07: the content first, applied by hand from the laptop, CI after
(ADR-0032 Updates):
1. ✅ 3a: the content of L2, decided topic by topic ([ADR-0066](adr/0066-l2-openstack-resources.md));
   answers B19 and C5.
2. ✅ 3b 2026-12-08: the state's bucket, its encryption with OpenBao Transit and the laptop's credentials
   ([ADR-0067](adr/0067-l2-state-bucket-encryption-and-credentials.md); answers B13 and B14),
   in three parts:
   * ✅ 3b-1 2026-12-08: the second bucket and the policy `akasha-ci-state` (runbook
     `aws-ci-state.md`);
   * ✅ 3b-2a 2026-12-08: the Transit keys and the policy `tofu-l2-state` in the stack
     `openbao`, the test of the key provider (answers A7);
   * ✅ 3b-2b 2026-12-08: the restore test of a snapshot (B13);
   * ✅ 3b-3 2026-12-08: the OpenStack user `tofu-l2` and its credential in OpenBao, the
     laptop's `/etc/hosts` line.
3. ✅ 3c 2026-12-08: the stack `l2-openstack-resources`, Cinder's over-subscription ratio, the first apply
   and its checks, in four parts (ADR-0066 Updates):
   * ✅ 3c-1: the stack's code, its lock file and runbook, without an apply;
   * ✅ 3c-2 2026-12-08: Cinder's `max_over_subscription_ratio = 1.0` (`reconfigure -t cinder`);
   * ✅ 3c-3 2026-12-08: the first apply from the laptop, the off-AWS copy, the daily user's
     password;
   * ✅ 3c-4: the Confirmation of ADR-0066, its test VM as `dhuy21`; Horizon's domain
     drop-down.
4. ✅ 3d 2026-12-14: CI applies L2 through a pull-based agent on a runner VM
   ([ADR-0068](adr/0068-ci-pull-based-tofu-agent.md), replacing the bastion wrapper of
   ADR-0032), in steps each planned and validated on its own:
   * ✅ 3d-1 2026-12-08: experiment, a `reader` credential cannot plan L2; a plan without
     refresh needs no OpenStack credential;
   * ✅ 3d-2 2026-12-08: ADR-0068;
   * ✅ 3d-3: the VM `runner` and insa's memory
     ([ADR-0069](adr/0069-runner-memory-and-insa-minimum.md)):
     * ✅ 3d-3a 2026-12-09: ADR-0069, a 512 MiB runner and a minimum of 1.5 GiB;
     * ✅ 3d-3b 2026-12-09: the alert on insa's memory (`akasha-memory-alert`, every 5 minutes,
       healthchecks.io check `akasha-insa-memory`), its alert path tested;
     * ✅ 3d-3c 2026-12-09: the gate measured again (1 746 MiB free in the worst case), the VM
       `runner` (L0 stack), its playbook, its DNS name and the OOM order; its openings come in
       3d-4 (OpenBao) and 3d-6 (OpenStack APIs);
   * ✅ 3d-4: the runner's identities
     ([ADR-0070](adr/0070-runner-identities-approle-and-roles-anywhere.md)):
     * ✅ 3d-4a 2026-12-09: ADR-0070, an OpenBao AppRole with token roles, IAM Roles Anywhere
       with the lab's intermediate CA;
     * ✅ 3d-4b 2026-12-09: OpenBao: the AppRole `runner`, the token roles `tofu-pr` and
       `tofu-main`, their policies, `core`'s firewall opening, the secret ID's bootstrap;
     * ✅ 3d-4c 2026-12-09: AWS: the PKI role `aws-runner`, the trust anchor, two roles and
       their profiles (pull requests read-only, main read-write), the signing helper and the
       certificate's renewal on the runner;
     * ✅ 3d-4d 2026-12-09: the GitHub App `akasha-ci-agent`, its key imported into Transit
       (sign only) and the `.pem` destroyed, the runner's check;
   * 3d-5: the agent's plans of pull requests
     ([ADR-0071](adr/0071-ci-agent-pull-request-plans.md)):
     * ✅ 3d-5a 2026-12-09: ADR-0071, a standard-library Python service, sandboxed jobs with an
       address allow-list, check runs as its record, a heartbeat;
     * 2026-12-09: production model for pull-request plans (ADR-0071 Updates): full plans with
       a per-job Keystone token, revoked after the job; Renovate's on the owner's `/plan`;
     * ✅ 3d-5b 2026-12-09: Keystone tokens of one hour (Kolla), revocation checked; the
       nodes' firewall opens the APIs' ports to the runner;
     * ✅ 3d-5c 2026-12-09: `tofu` and the provider mirror on the runner, the jobs' CLI and
       backend configurations;
     * ✅ 3d-5d 2026-12-09: the agent's code and 41 unit tests, two independent reviews (fixes and
       accepted risks in ADR-0071 Updates);
     * ✅ 3d-5e 2026-12-10: the agent deployed on the runner (role `runner_agent`); the
       Confirmation passed: the sandbox's probe, one plan of an L2 pull request and none after a
       restart, the Discord alert of a stopped agent (fixes: the probes' timeout, the job's
       `OS_ALLOW_REAUTH=false`, L2's ignored `image_cache_path`);
   * 3d-6: plans of `main`, `/apply`, the nightly drift plan, the ruleset's required check
     ([ADR-0072](adr/0072-ci-agent-main-plans-applies-and-drift.md)):
     * ✅ 3d-6a 2026-12-10: ADR-0072 (a check on every pull request, plans of `main` kept 24
       hours, drift with narrow credentials, the image out of the applied stack, Renovate kept
       to its branches);
     * ✅ 3d-6b 2026-12-10: the agent's code (plans of `main`, `/apply`, `/plan`, the nightly
       drift plan), L2's image lookup and the upload script, 79 unit tests, an independent
       review (PRs #196 to #199);
     * ✅ 3d-6c 2026-12-12: deployment; the App's pull requests write (the first plan of `main`
       could not comment: HTTP 403, PR #201); the first apply by the agent (`/apply` on #201:
       the image forgotten by the state, then "No changes."), the state copied off AWS before
       and after; the emergency runbook;
     * ✅ 3d-6d 2026-12-14: the rulesets (`main` requires `tofu-plan · l2` from the App; Renovate
       kept to `renovate/**`); the Confirmation of ADR-0072 on the lab: `/apply` refusals, a
       forged status refused by the ruleset, an apply, a drift made by hand alerted at 03:00 and
       undone; the drift report shown on Discord (PRs #203, #206);
   * ✅ 3d-7 2026-12-14: the Confirmation of ADR-0068 (ADR-0068 Updates); A25 answered: the
     runner's memory during plans and applies, its QEMU process and `insa`'s memory
     (ADR-0069 Updates).

**P3 done on 2026-12-14.**

## P4 — L3 Kubernetes

K3s (1 server + 2 workers) on Nova with anti-affinity, OCCM, Cinder CSI, Octavia-OVN load
balancer, etcd snapshots to S3 with a tested restore. The CI node first planned here is decided
in P5 (open question B28). Steps approved by the owner on 2026-12-18:

* ✅ 4a 2026-12-18 — design: root disks and metadata, how the cluster's API is reached, who
  applies L3 ([ADR-0074](adr/0074-k3s-vms-disks-access-and-first-apply.md)).
* ✅ 4b 2026-12-19 — identities and paths: the application credentials of `tofu-l3` and
  `k3s-cloud` in OpenBao, the policy `tofu-l3-state`, the opening from `ext` to five OpenStack
  APIs on the router and `os-ctl01` (PR #218, ADR-0066 Updates).
* ✅ 4c 2026-12-19 — the stack `l3-k8s`: server group, ports, security groups, the three VMs
  (PR #220); the whole path from the VMs to the OpenStack APIs checked (ADR-0074 Updates).
* ✅ 4d 2026-12-19 — K3s v1.37.3 with the official collection, pinned and hardened (PRs #223,
  #224, ADR-0075); a second run does not restart it. Upgraded to v1.37.4 on 2026-12-22 (PR #235,
  ADR-0075 Updates).
* 4e — the cluster's link to OpenStack ([ADR-0076](adr/0076-k3s-link-to-openstack.md)):
  * ✅ 4e-1 2026-12-19 — the cloud provider: nodes initialised, CoreDNS running (PR #226);
  * ✅ 4e-2 2026-12-20 — Cinder volumes: data follows a pod from one worker to the other (PR #228);
  * ✅ 4e-3 2026-12-20 — load balancers: a page opened from the laptop, and no failed request when a
    worker is cut, with `externalTrafficPolicy: Local` (PR #231).
* 4f — etcd's backup ([ADR-0077](adr/0077-k3s-etcd-backup.md)):
  * ✅ 4f-1 2026-12-22 — snapshots off-site twice a day with restic, watched by healthchecks.io: a
    snapshot taken out of the repository has the same SHA-256 as on the server (ADR-0077 Updates);
  * ✅ 4f-2 2026-12-26 — the server's VM destroyed and the cluster rebuilt on a new one from the
    snapshot sent off-site: the data of the snapshot's moment is back, the workers join unchanged,
    the backup runs again (PRs #238, #239, ADR-0077 Updates). A compute's kernel panic stopped it
    halfway; the computes now boot without KVM's async page faults (PR #240, ADR-0078).
* 4g — the cluster watched, tested and measured:
  * ✅ 4g-1 2027-01-01 — the cluster in the home node's monitoring
    ([ADR-0079](adr/0079-k3s-vms-in-the-home-monitoring.md)): a floating IP per worker, a node
    exporter on each VM, the home node scrapes the three and probes the API; a node exporter
    stopped on a worker brought `TargetDown` to Discord, then its resolution (PRs #242 to #244,
    ADR-0079 Updates);
  * 4g-2 — failure tests (ADR-0074, ADR-0076):
    * ✅ 4g-2a 2027-01-01 — a worker that hangs behind a load balancer (`openstack server pause`,
      3 minutes): OVN took it out after 21 to 27 s, 7 requests failed of 151, 2 more just after it
      ran again; its clock stayed 187 s behind until timesyncd was restarted (ADR-0076 Updates);
    * ✅ 4g-2b 2027-01-01 — a worker lost with a volume (`poweroff -ff`): by default the new pod waits
      for the volume as long as the worker is off (12 minutes here); the out-of-service taint moved
      it in 25 s, no line lost (ADR-0076 Updates);
    * ✅ 4g-2c-0 2027-01-01 — the K3s VMs' clock: chrony, the router as only source every 16 s, a
      step at any update; after a pause of 60 s, right again 93 s later by itself, against 369 s
      with 64 s polls and up to 34 minutes before (PRs #248, #249, ADR-0080 Updates);
    * ✅ 4g-2c 2027-01-02 — the server live-migrated to the other compute and back, about 30 s
      each way: the API out for at most 1.4 s from inside the cluster and 2.9 s through its
      floating IP, K3s not restarted, no OOM (`infra/scripts/live_migrate.py`, ADR-0074 Updates);
    * 4g-2d — `os-ctl01` restarted;
  * 4g-3 — the memory measured: the cuts of B1 are chosen from it before P5.
* 4h — L3 handed to the CI agent, with its own credential: plans of pull requests, `/apply`,
  drift.

## P5 — L4 platform

Argo CD bootstrapped once, then ApplicationSets from `akasha-gitops`; Traefik + Gateway API,
cert-manager (OpenBao issuer acceptance test) + trust-manager, External Secrets (OpenBao
acceptance test), Kyverno, CloudNativePG, kube-prometheus-stack, Loki, Alloy, ARC runners.

Done when: recreating the cluster converges the platform with no manual step.

## P6 — L5 application

NovaShop rebuilt as container images (fixing the TD2 defects listed in
[research/00](research/00-td2-baseline-assessment.md)), CI (lint, test, build, scan, SBOM,
sign, attest), GitOps promotion dev → prod.

## P7 — Operations

SLOs and alerts, runbooks, backup and restore drills (off-site AWS S3), failure drills (live
migration, evacuation, CI-node preemption), postmortems, KSM A/B measurement, optional `net01`.
