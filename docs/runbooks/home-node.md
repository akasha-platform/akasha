# Home node: base settings, packages and firewall

Design: [ADR-0058](../adr/0058-home-node-base.md). The home node is the owner's spare laptop at
home, outside `insa`'s failure domain. It carries `tag:akasha-home` on the tailnet and is managed
by the role `home_base` (`infra/ansible/playbooks/home.yml`).

Nothing that identifies it is committed: Ansible reaches it through the alias `akasha-home` of the
operator's `~/.ssh/config`, which holds its Tailscale address and its user.

## Before the first run

* **Tailnet:** the policy has `tag:akasha-home` in `tagOwners`, a grant from `akasha-laptop` to
  `tag:akasha-home` on `tcp:22`, and the tests (template in
  [host-tailscale.md](host-tailscale.md)). The laptop was tagged at its keyboard with
  `sudo tailscale up --advertise-tags=tag:akasha-home --force-reauth`.
* **SSH:** `ssh -o LogLevel=error akasha-home true` works from the work laptop, and the host key
  is in `~/.ssh/known_hosts` (the inventory refuses unknown keys).
* **Docker** was removed by hand, once (P2 step 7d-0c); the role only checks that it is absent.

## Run the role

`sudo` on the home node asks for a password: `-K`.

```bash
cd infra/ansible
uv run ansible-playbook playbooks/home.yml -K --check --diff
uv run ansible-playbook playbooks/home.yml -K
uv run ansible-playbook playbooks/home.yml -K      # second run: changed=0
```

What the role does, in this order:

| Part | Files or packages | Takes effect |
|---|---|---|
| Lid | `/etc/systemd/logind.conf.d/akasha.conf` (`HandleLidSwitch*=ignore`); the sleep targets must stay masked | at the next boot (logind is not restarted) |
| Wi-Fi | `/etc/NetworkManager/conf.d/akasha.conf` (`wifi.powersave=2`), then `nmcli general reload conf` | at the next Wi-Fi connection |
| SSH | `/etc/ssh/sshd_config.d/akasha.conf`: no passwords, no root, no X11 or agent forwarding; checked with `sshd -t`, then `sshd` is reloaded and `sshd -T` is read back | now; open sessions are kept |
| Packages | purges `cups cups-daemon cups-browsed cups-core-drivers avahi-daemon avahi-utils ipp-usb modemmanager`; stops first if apt's dry run lists any other package | now |
| Docker | checks that no Docker package is installed | — |
| Firewall | table `inet akasha`, loaded commit confirmed by the role `nft_commit` in its table scope | now, and at boot through `akasha-firewall.service` |

## Firewall

The input chain drops by default. It accepts:
* loopback and established traffic;
* the ICMP and ICMPv6 messages the network needs (errors, neighbour and router discovery,
  multicast listener queries);
* DHCP and DHCPv6 replies;
* Tailscale's WireGuard port (UDP 41641);
* SSH on `tailscale0` only.

Nothing else answers from the home network.

Tailscale keeps its own rules in other tables (iptables-nft's `ip filter`, or its own nftables
table). The role never touches them: it loads only `table inet akasha`, and checks after each run
that Tailscale's `ts-input` chain is still there. **Keep `nftables.service` off:**
* its boot file `/etc/nftables.conf` starts with `flush ruleset`;
* its stop flushes the whole rule set.

The role stops if it finds the service enabled.

The commit-confirmed loading works as on the router:
1. A timer is armed (`akasha-firewall-rollback.timer`, 180 s) that restores the previous table, or
   none.
2. The new rules are loaded.
3. Ansible opens a new SSH connection.
4. Only then are the timer stopped and the rules written to the boot file
   `/etc/akasha/firewall.nft`.

If the new rules block SSH, the timer restores the previous table and the run fails. The boot file
keeps the last confirmed rules.

```bash
# On the home node:
sudo nft list table inet akasha
systemctl status akasha-firewall.service akasha-firewall-rollback.timer
sudo journalctl -k -g 'akasha drop input' --since -1h      # logged drops (5 per minute)
sudo ss -tulnp      # outside 127.0.0.1 and ::1: sshd and tailscaled only (home-monitoring.md)
```

## Failure modes

### SSH to the home node fails

- **Symptom:** `ssh akasha-home` times out or is refused.
- **Diagnosis:**
  - On the work laptop, `tailscale status`: is the home node online?
  - At the home node's keyboard:
    - `tailscale status --self`;
    - `systemctl status akasha-firewall.service`;
    - `sudo nft list table inet akasha`.
- **Mitigation:**
  - **The home node is offline on the tailnet:** it is a Wi-Fi or power problem at home.
  - **fail2ban banned the work laptop's tailnet address** after failed logins (it keeps its own
    table): `sudo fail2ban-client status sshd`, then `sudo fail2ban-client set sshd unbanip <address>`.
  - **The firewall is the cause:** at the keyboard, run `sudo nft delete table inet akasha`.
    This removes akasha's rules until the next boot. Then fix the rules and rerun the role.
- **Rollback:**
  - `sudo systemctl disable akasha-firewall.service`;
  - `sudo rm /etc/akasha/firewall.nft`.

  The table is then not loaded at boot.

### Tailscale's rules are missing

- **Symptom:** the role's last check fails on `tailscale=present`.
- **Diagnosis:**
  - `sudo nft list chains | grep ts-`;
  - `journalctl -u tailscaled -b | grep -i -m3 'iptables\|nftables'`.
- **Mitigation:** `sudo systemctl restart tailscaled`. It writes its rules again. Run this at the
  keyboard: the restart drops the tailnet for a few seconds.

### A package comes back or apt would purge more

- **Symptom:** the role stops at "apt would also purge …".
- **Mitigation:** read the listed packages. If they must go too, add them to `home_base_purge` in
  a pull request. Otherwise remove the dependency that pulls them in.

## Links

* ADR-0058 (the home node), ADR-0037 (commit-confirmed loading, `nft_commit`).
* Runbooks: [host-tailscale.md](host-tailscale.md) (the tailnet policy),
  [router.md](router.md) (the same loading, in the ruleset scope).
