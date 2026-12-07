---
status: accepted
date: 2026-12-06
decision-makers: dhuy21
---

# Kolla's host sysctls go to `/etc/sysctl.d/99-kolla.conf`

## Context and Problem Statement

Step 8c-1 shut `os-ctl01` down cleanly for the first time since Kolla deployed it (ADR-0061).
Once it was back, HAProxy exited at every start, keepalived held no VIP, 11 to 14 services were
unhealthy and the cloud's APIs did not answer:
* HAProxy could not bind the VIPs: `cannot bind socket (Cannot assign requested address) for
  [10.10.0.100:…]`, then `Some protocols failed to start their listeners! Exiting.`;
* keepalived's `check_alive` follows HAProxy, so it failed and keepalived took no VIP;
* ProxySQL listens on the internal VIP only (`roles/loadbalancer/templates/proxysql/
  proxysql.yaml.j2:22`). It started without that listener, kept running and stayed healthy (its
  check does not use the VIP), so the services had no database.

The cause (VERIFIED):
* Binding an address the host does not hold yet needs `net.ipv4.ip_nonlocal_bind=1`. Kolla sets it,
  with `net.ipv6.ip_nonlocal_bind=1` and `net.unix.max_dgram_qlen=128`, on the load-balancer hosts
  (`roles/loadbalancer/tasks/config-host.yml:13-16`), and writes them to `kolla_sysctl_conf_path`,
  which is `/etc/sysctl.conf` by default (`group_vars/all/common.yml:375` at the pinned commit; the
  same on `master`).
* **Debian 13 no longer reads `/etc/sysctl.conf` at boot** (trixie release notes, 5.1.15:
  "systemd-sysctl no longer reads /etc/sysctl.conf … Consider putting local configuration into
  file snippets named /etc/sysctl.d/*.conf"). The nodes' `/etc/sysctl.d/` holds only Debian's
  README.
* Kolla applied the values at runtime during the deployment, so everything worked until the first
  boot.

`sudo sysctl -p /etc/sysctl.conf` and a restart of ProxySQL restored the controller on
2026-12-06; without a lasting fix the next boot breaks it again.

The computes have `net.bridge.bridge-nf-call-iptables=1` and `…-ip6tables=1` in the same file,
from `roles/nova-cell/tasks/config-host.yml:11-21`. The kernel already sets both to 1 when
`br_netfilter` loads (Linux 6.12, `net/bridge/br_netfilter_hooks.c:1255-1256`), so they are not
affected in practice.

## Decision Drivers

* The cold boots of step 8c-2 and every later boot of the lab must not need a manual fix.
* Stay within what Kolla-Ansible supports, and follow Debian's advice.
* Touch nothing on `insa` (ADR-0027): the fix is on the OpenStack VMs only.

## Considered Options

* **Kolla's own variable**: `kolla_sysctl_conf_path: /etc/sysctl.d/99-kolla.conf`, then
  `kolla-ansible reconfigure -t loadbalancer`.
* A symlink `/etc/sysctl.d/99-sysctl.conf → ../sysctl.conf` from akasha's role `os_node_prep`,
  which restores Debian 12's behaviour.

## Decision Outcome

Chosen by the owner on 2026-12-06: **Kolla's own variable**, in
`infra/kolla/globals.d/60-host.yml`.

* Kolla writes each host sysctl it manages to `/etc/sysctl.d/99-kolla.conf`, which
  `systemd-sysctl` reads at boot. `ansible.posix.sysctl` creates the file when it is missing
  and applies it with `sysctl -p <file>`.
* `reconfigure -t loadbalancer` writes the controller's three values now. The computes' two
  values move to the new file at the next `reconfigure` or `deploy` of `nova-cell`; until then
  the kernel's defaults hold.
* The old lines in `/etc/sysctl.conf` stay: nothing reads them.

### Consequences

* Good, because the fix uses a variable Kolla documents for this purpose and the location
  Debian recommends.
* Good, because every later Kolla role that sets a sysctl writes it to the same file.
* Bad, because the change waits for a Kolla run per role: a sysctl that only a role not run
  since this change sets would still be lost at boot (today none matters, see above).
* Bad, because it depends on the variable staying in place until Kolla changes its default
  (not reported upstream yet).

### Confirmation

* `reconfigure -t loadbalancer`: `failed=0`; the changed tasks and the handlers are read from
  the log.
* `/etc/sysctl.d/99-kolla.conf` on `os-ctl01` holds the three values, and
  `systemd-sysctl --cat-config` lists it.
* Step 8c-2: after the hard power-off, `os-ctl01` boots with `ip_nonlocal_bind=1`, HAProxy
  running, both VIPs held and ProxySQL listening on the internal VIP, without manual steps.

## Updates

* 2026-12-06 (P2 step 8c-2): **confirmed.** After the hard power-off of the six VMs,
  `os-ctl01` booted with `ip_nonlocal_bind=1`; HAProxy, keepalived and ProxySQL ran with no
  restart, both VIPs were held and ProxySQL listened on the internal VIP, without manual steps.
  The computes kept `bridge-nf-call-iptables=1` (the kernel's default once `br_netfilter` is
  loaded). The clean restart of step 8e (2026-12-07) showed the same through
  `infra/scripts/lab-health.sh`.

## More Information

* Kolla-Ansible at the pinned commit: `ansible/group_vars/all/common.yml` (`set_sysctl`,
  `kolla_sysctl_conf_path`), `ansible/roles/sysctl/tasks/main.yml`,
  `ansible/roles/loadbalancer/tasks/config-host.yml`, `ansible/roles/nova-cell/tasks/
  config-host.yml`, `ansible/site.yml` (play "Apply role loadbalancer").
* Debian 13 release notes, "/etc/sysctl.conf is no longer honored":
  https://www.debian.org/releases/trixie/release-notes/issues.en.html
* Related: ADR-0027, ADR-0053, ADR-0054, ADR-0061; open question A1.
