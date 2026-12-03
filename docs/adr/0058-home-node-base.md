---
status: accepted
date: 2026-11-30
decision-makers: dhuy21
---

# The home node: a tagged tailnet server, managed by Ansible, hardened before it watches the lab

## Context and Problem Statement

Open question B20 proposes the owner's spare laptop at home as a second site outside `insa`'s
failure domain. After Octavia, `os-ctl01` has about 230 MiB above its 1 GiB floor, and the
owner chose to move Prometheus' server and Alertmanager to that laptop, then to add an external
watcher there (ADR-0057 Updates). P2 step 7d starts with the laptop itself (B20 step 0): what
is it on the tailnet, how is it managed, and what must change on it before it reaches the lab?

What the laptop is (read-only inspection, 2026-11-30):
* Debian 12 (kept on LTS by the owner), `multi-user.target`, 4 threads, 3783 MiB of memory
  and no swap, a 120 GB SSD (9 GB used); mains power only, no battery; Wi-Fi only (the
  Ethernet port is not cabled);
* the sleep, suspend, hibernate and hybrid-sleep targets are masked; `HandleLidSwitch` is left
  at its default;
* Tailscale 1.96.4: no tag, key expiry off, routes not accepted;
* SSH: keys only, no root login; X11 and agent forwarding allowed; `sudo` asks for a password;
* Docker with four containers: `cloudflared` (a Cloudflare Tunnel to the Internet), `traefik`
  and `postgres`, running, and an exited `hello-world`. Docker publishes ports 80, 443, 8080
  and 5432 on every interface, past any host firewall;
* also listening: `cupsd` (631), `avahi-daemon` (mDNS); `ModemManager` and `cups-browsed`
  run; no host firewall besides Docker's tables; `fail2ban`, `smartmontools` and
  unattended upgrades run; the clock is synchronised by `systemd-timesyncd`.

The tailnet today (runbook `host-tailscale.md`): one grant gives the owner's work laptop
(`akasha-laptop`) the lab's subnets; `insa`'s firewall forwards `tailscale0` to the lab and
the tailnet policy decides who may use that path. A tagged device belongs to the tailnet, not
to the user, so it is outside `autogroup:self`.

Tailscale's CLI (VERIFIED, `cmd/tailscale/cli/up.go` and `set.go` at v1.96.4):
* changing the tags through `tailscale up` is not a simple edit: it starts a new login, and
  `--force-reauth` warns that the connection may drop, so it is not run over SSH;
* a later `tailscale up` that omits a non-default setting such as the tags fails with
  "requires mentioning all non-default flags" instead of dropping it;
* `tailscale set` has no tag flag: `tailscale set --accept-routes` leaves the tags alone.

## Decision Drivers

* The laptop holds the lab's monitoring and, through the tailnet, a path to the lab: it is
  hardened first, and it gets no more than it needs.
* If it is compromised, the owner's other devices stay out of its reach.
* Nothing that identifies it (name, addresses, user, Wi-Fi network) is committed.
* The same tools and reviews as the lab (Ansible, dry runs, commit-confirmed firewall).

## Considered Options

* **Identity on the tailnet:** **a tag, `tag:akasha-home`**; the owner's device, with a grant
  bound to its address (like `akasha-laptop`).
* **Management:** **Ansible from the work laptop**; commands in a runbook.
* **`sudo` for Ansible:** **the password at each run (`-K`)**; passwordless `sudo` as on the lab
  VMs.
* **Docker and its containers:** **removed, volumes included**; a dump of `postgres` first;
  kept.
* **Printing, mDNS and modem services:** **purged**; disabled; kept.
* **Host firewall:** **inbound dropped by default, SSH on `tailscale0` only**; SSH from the
  home network too.

## Decision Outcome

Chosen by the owner on 2026-11-30 (the options in bold).

* **Tailnet:** the laptop carries `tag:akasha-home`, owned by the owner (`tagOwners`). The owner
  applies it at the laptop's keyboard with `tailscale up --advertise-tags=tag:akasha-home
  --force-reauth`, after the policy below is saved. The policy gets:
  * a grant from `akasha-laptop` to `tag:akasha-home` on `tcp:22`;
  * tests: `akasha-laptop` reaches `tag:akasha-home:22`; `tag:akasha-home` reaches neither the
    lab nor the owner's devices.

  The grants from `tag:akasha-home` to the lab's exporters come with step 7d's monitoring,
  each named by address and port; so does `--accept-routes`. The real policy stays in
  `~/akasha-private` (it names the owner's login); the runbook's template gains these lines.
* **Ansible:** host `akasha-home` in a group `home_nodes` of the inventory, reached through an
  alias of the owner's `~/.ssh/config` (address and user stay there, as for `insa`). Runs ask
  for the `sudo` password (`-K`). A role `home_base`:
  * `logind`: a drop-in setting `HandleLidSwitch`, `HandleLidSwitchExternalPower` and
    `HandleLidSwitchDocked` to `ignore`; it checks that the sleep targets stay masked;
  * NetworkManager: Wi-Fi power saving off (`wifi.powersave = 2` in a `conf.d` file named
    `akasha`);
  * SSH: a drop-in with no passwords, no root, no X11 or agent forwarding;
  * the packages `cups`, `cups-browsed`, `avahi-daemon` and `modemmanager` purged, after a dry
    run lists what apt would remove;
  * Docker absent (checked; its removal is a separate, confirmed step);
  * a firewall: table `inet akasha`, input dropped by default except loopback, established
    traffic, ICMP and ICMPv6 needed for the network, Tailscale's WireGuard port (UDP 41641,
    direct connections) and SSH on `tailscale0`; loaded commit confirmed by the role
    `nft_commit`, as on the router;
  * unattended upgrades, `smartmontools`, `fail2ban` and `systemd-timesyncd` stay as they are.
* **Docker's removal** is irreversible and runs once, before the role, as its own confirmed
  step: the containers, images, volumes and networks, then the packages and Docker's apt
  source. The owner deletes the tunnel in Cloudflare's dashboard.
* **By hand, at the laptop:** BIOS "Power On with AC Attach", so that it starts again after a
  power cut.

### Consequences

* Good, because a compromised laptop reaches only what a grant names: today SSH from nowhere
  but the work laptop, and nothing in the lab.
* Good, because nothing listens on the home network any more, and Docker no longer publishes
  a database to it.
* Good, because the configuration is code and can be checked with a dry run.
* Bad, because the Cloudflare Tunnel's service and its database are gone for good.
* Bad, because a Tailscale failure leaves only the laptop's keyboard; the owner is at home.
* Bad, because the laptop has no battery and Wi-Fi only: power cuts and Wi-Fi drops are gaps in
  what it watches.
* Neutral: applying the tag starts a new login; the device's other settings are kept.

### Confirmation

* The tailnet policy saves, its tests pass, and `tailscale status` on the laptop shows the tag.
* SSH from the work laptop works through the alias; from the home network, nothing answers.
* Docker, its data and its packages are gone; `ss` lists only `sshd` and `tailscaled`.
* The role's second run reports `changed=0`; the firewall's rollback timer is confirmed.
* After a reboot at the owner's hand, the laptop comes back on the tailnet by itself.

### Implementation (2026-12-03): step 7d-0

* **Tailnet** (7d-0c):
  * the policy with `tagOwners`, the grant and the two tests saved; the console ran the tests;
  * the owner tagged the laptop at its keyboard; it kept its Tailscale address, and its key
    does not expire;
  * the work laptop reaches it through the alias, over Tailscale only.
* **Docker's removal** (7d-0c), after a read-only inventory and an independent review of the
  script:
  * what was there:
    * four containers (`cloudflared`, `traefik`, `postgres`, an exited `hello-world`) and 11
      images, seven of them without a container;
    * one volume (postgres' data, about 80 MB);
    * ports 80, 443, 8080 and 5432 published on every interface; `traefik` held
      `docker.sock`;
  * what was removed, by a transient unit, in 12 s:
    * the containers;
    * the six Docker packages, and `slirp4netns` and `libslirp0` (apt's dry run showed they
      pulled nothing else);
    * `/var/lib/docker`, `/var/lib/containerd`, `/etc/docker`, `/etc/containerd`;
    * `/opt/homelab`, the Compose files of these containers and older homelab directories,
      removed at the owner's choice;
    * Docker's apt source and key, and the group `docker`;
  * the owner removes the Cloudflare tunnel and its DNS records.

  Docker's iptables chains, its two bridges and `ip_forward=1` stay until the next reboot.
* **The role `home_base`** (7d-0d, 7d-0e):
  * code and documentation in one pull request, after an independent review. The review found
    two blockers, both fail-closed and fixed before any run:
    * a back-reference in a bare `assert` expression, which Jinja unescapes;
    * the rollback's save failing when the table did not exist yet;
  * dry runs:
    * on the router, the shared role `nft_commit` changed nothing (only the dry-run check of
      the rules reports a temporary file);
    * on the home node, `failed=0`, and apt's dry run listed the eight packages only;
  * the first run, `changed=17`:
    * the three drop-ins and the two reloads;
    * the purge;
    * the table loaded commit confirmed and confirmed over a new SSH connection, and
      `akasha-firewall.service` enabled;
  * the role's checks passed:
    * `sshd -T`;
    * the unit, the confirmed file and fingerprint, `policy drop`;
    * Tailscale's `ts-input` still present;
    * only `sshd` and `tailscaled` listening;
  * the second run reported `changed=0`.

  apt lists 26 libraries that nothing needs any more (printing filters, modem libraries); the
  role runs no autoremove.
* **Not checked here, the owner's own steps:** the BIOS setting, a reboot, and a connection
  test from the home network.

## Updates

* 2026-12-03, before the role `home_base` was written (P2 step 7d-0d), with the owner's choice:
  * **The firewall's loading.** The role `nft_commit` assumed that akasha owns the whole rule
    set, as on the router and the VMs:
    * the template starts with `flush ruleset`;
    * the rollback and the fingerprint cover the whole rule set;
    * `nftables.service` loads `/etc/nftables.conf` at boot, and its stop flushes everything.

    On the home node, Tailscale keeps its own rules (its `ts-*` chains in iptables-nft's
    tables). Used as it was, the role would have flushed them at every load, and its
    fingerprint would have changed whenever Tailscale changed them.

    Options weighed:
    * **a table scope added to `nft_commit`;**
    * a firewall like `insa`'s (role `host_firewall`), without commit-confirmed loading;
    * `nft_commit` as it was.

    The owner chose the table scope. It is an option of the role whose default keeps the
    router and the VMs unchanged (ADR-0037 Updates). On the home node:
    * the template replaces only `table inet akasha`;
    * the rollback and the fingerprint cover that table alone;
    * `akasha-firewall.service` loads it at boot, without a flush and without an `ExecStop`, as
      on `insa`;
    * `nftables.service` stays off, and the role stops if it is enabled.
  * **The packages.** apt's dry run on the home node shows that:
    * `cupsd` belongs to `cups-daemon`, not to `cups`;
    * purging `cups-daemon` also purges `cups-core-drivers`;
    * purging `avahi-daemon` also purges `avahi-utils` and `ipp-usb`.

    The role purges these eight packages and stops before the purge if apt would remove any
    other. `libnss-mdns` and `avahi-autoipd` stay: no daemon runs from them.
  * **The firewall's rules,** made precise: ICMPv6 neighbour and router discovery (hop limit
    255) and multicast listener queries come before the conntrack rules, and DHCP and DHCPv6
    replies are accepted. SSH is accepted on `tailscale0` from any tailnet address: the tailnet
    policy decides who. Before loading, Ansible checks that its own connection comes from the
    tailnet's ranges.
  * **Tailscale** on the home node is now 1.104.7: it updated itself after the inspection.

## More Information

* Inspection of the laptop: P2 step 7d-0a, 2026-11-30 (not committed: it names the device).
* Tailscale's CLI: `cmd/tailscale/cli/up.go`, `cmd/tailscale/cli/set.go` (v1.96.4).
* Related: ADR-0015, ADR-0026, ADR-0057; runbooks `host-tailscale.md`, `router.md`
  (commit-confirmed loading); open question B20.
