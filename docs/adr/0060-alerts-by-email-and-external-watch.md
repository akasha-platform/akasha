---
status: accepted
date: 2026-12-04
decision-makers: dhuy21
---

# Alerts by email, probes from the home node, and an external dead man's switch

## Context and Problem Statement

Since step 7d-2 (ADR-0059), Prometheus and Alertmanager run on the home node, but every alert goes
to a receiver without notifications. Nothing watches the home node itself, and nothing measures
`insa` directly: `LabUnreachable` cannot tell a dead `insa` from a dead home link. ADR-0015 asks
for "a second scraper or a dead-man's-switch alert" outside the failure domain it watches. This is
step 7d-1, open questions B20 (1) and C3. Where do alerts go? What watches the watcher? What is
probed, and with which tool?

Facts checked before deciding (step 7d-1a, 2026-12-04):
* the work laptop pings `insa`'s tailnet address: 3 out of 3, about 60 ms, so `insa` answers
  ICMP on `tailscale0`;
* the home node has the sensors `coretemp` (3 temperatures), `acpitz` and `x86_pkg_temp`, a Wi-Fi
  signal on `wlo1`, `libnss-systemd`, and no failed unit;
* Kolla's blackbox exporter on `os-ctl01` already probes the 14 HTTPS endpoints of the APIs, and
  the home node scrapes `probe_success` and `probe_ssl_earliest_cert_expiry`: the earliest
  certificate expires in 359 days.

## Decision Drivers

* An alert reaches the owner, including when the home node, its Prometheus or its link is dead.
* The supply chain rules of ADR-0022: upstream releases pinned by version, hash and publication
  time.
* Nothing new on `insa` (ADR-0027), nothing listening on the home network (ADR-0058).
* No secret in the repository; secrets out of configuration files where the tools allow it.
* One alert path, one set of rules, tested with `promtool`.

## Considered Options

* **Receiver:**
  * **email;**
  * a Telegram bot;
  * ntfy;
  * a Discord webhook.
* **Sending account:**
  * **the owner's main Gmail, with an app password;**
  * a Gmail account only for akasha;
  * a transactional mail service (Brevo, Resend).
* **The watcher of the watcher:**
  * **an external service with a free plan, pinged by Alertmanager's `Watchdog`;**
  * none;
  * another machine of the owner.
* **The service:**
  * **healthchecks.io:**
    * 20 checks, periods from one minute;
    * open source (BSD-3), self-hostable;
  * Dead Man's Snitch: one check, hourly at best;
  * Better Stack: 10 heartbeats, closed source;
  * Cronitor: 5 monitors;
  * UptimeRobot: heartbeats are not in its free plan (INFERRED).
* **Probe tool:**
  * **the blackbox exporter**, in the role `home_monitoring`;
  * Gatus, the owner's first choice, dropped after the research (VERIFIED, v5.38.0):
    * no binary, checksum or signature on its releases: a source build with a pinned Go;
    * ICMP as non-root only through `net.ipv4.ping_group_range`, which Debian 12 leaves at
      "nobody", so a host-wide setting to change;
    * no CA file option, only `SSL_CERT_DIR`;
    * a second email path, its password in an environment variable;
    * no outgoing heartbeat;
  * Uptime Kuma: a Node.js application with a web UI and a database to manage.
* **`insa`:**
  * **ICMP echo to its tailnet address, through a grant for ICMP only;**
  * `tailscale ping`: no grant, but it proves tailscaled, not `insa`'s kernel;
  * no probe.
* **The APIs and their certificate:**
  * **rules on the metrics of Kolla's blackbox exporter, which the home node already scrapes;**
  * a probe of Keystone from the home node, with a new grant to port 5000.
* **The Wi-Fi network's name, a label of the node exporter's `wifi` collector:**
  * **dropped at scrape time;**
  * kept.

## Decision Outcome

Chosen by the owner on 2026-12-04 (the options in bold).

* **Alertmanager sends alerts by email**:
  * through `smtp.gmail.com:587` with STARTTLS, from and to the owner's main Gmail account;
  * an app password (Google's 2-Step Verification is required; the password is revoked when the
    account's password changes; Gmail sends at most 500 messages a day);
  * grouped by `alertname` and `site`, 30 s wait, 5 min interval, a reminder every 12 h, a
    message when resolved;
  * `Watchdog` never goes to email.
* **The secrets stay out of the repository and of the configuration files:**
  * the addresses, the app password and the ping URL live in `~/akasha-private/` on the work
    laptop;
  * Ansible writes them on the home node, `0600` and owned by root, without logging them;
  * systemd hands them to Alertmanager's unit only (`LoadCredential=`). Alertmanager reads them
    with `smtp_auth_password_file` (since 0.25) and `url_file` (since 0.26).
* **The dead man's switch is healthchecks.io:**
  * one check, period 5 min, grace 15 min, notifications by email;
  * Alertmanager routes `Watchdog` to a webhook on the check's ping URL, every 5 min, without
    "resolved" messages and with a fixed payload: the service learns no label;
  * the home node, Prometheus, Alertmanager, their rules or the home link dying all stop the
    pings, and the owner gets an email about 20 minutes later.
* **The blackbox exporter runs on the home node,** in the role `home_monitoring`, like the other
  programs:
  * pinned upstream release (v0.29.1), SHA-256 and publication time checked, Renovate;
  * hardened unit on 127.0.0.1;
  * `CAP_NET_RAW` for ICMP and nothing else: it falls back to a raw socket when unprivileged ICMP
    is refused (VERIFIED, `prober/icmp.go`), so no host-wide setting changes;
  * probes:
    * `insa`: ICMP echo to its tailnet address;
    * OpenBao: `https://10.10.0.12:8200/v1/sys/health` with the lab's root CA, 200 expected
      (503 when sealed).
* **Tailnet:** two grants from `tag:akasha-home` and their tests:
  * `icmp:*` to `akasha-host`, which opens no TCP or UDP port;
  * `tcp:8200` to `10.10.0.12`.
* **The node exporter on the home node** adds:
  * the collector `systemd`, for the akasha units, `tailscaled`, `ssh` and the time service;
  * the collector `wifi`, its `ssid` and `bssid` labels dropped by Prometheus at scrape time;
  * the temperatures, already collected by `hwmon`.
* **New rules,** each covered by `promtool test rules`:
  * `InsaUnreachable`: no ICMP answer for 3 min. It inhibits `LabUnreachable` and the lab's
    `TargetDown`, since a dead `insa` explains them;
  * `OpenBaoSealed` (status 503) and `OpenBaoDown` (no answer);
  * `ApiEndpointDown`: a probe of Kolla's blackbox exporter fails for 5 min;
  * `ApiCertificateExpiring`: less than 30 days left;
  * `HomeCpuTooHot`: above 90 °C on `coretemp` for 10 min;
  * `SystemdUnitFailed`: a unit in `failed` for 5 min;
  * `HomeWifiWeak`: below −75 dBm on average over 10 min, for 15 min.

### Consequences

* Good, because an alert reaches the owner, and the death of the whole home side is caught from
  outside.
* Good, because one alert path, one set of tested rules, and every binary pinned like the others.
* Good, because `insa` gets a probe without any change on it, and the APIs without a new grant.
* Bad, because the app password opens the owner's main mailbox over IMAP and SMTP, not only
  sending. The owner accepted it; a sender account only for akasha remains the mitigation.
* Bad, because healthchecks.io learns the home node's public address and a ping every 5 minutes,
  and a third party is now in the alert path.
* Bad, because while the home link is down no email leaves the home node: only healthchecks.io
  reports, and only that the pings stopped.
* Neutral: the probes of the APIs run inside the lab (Kolla's), so a dead `os-ctl01` shows as
  `TargetDown` rather than as failed probes.

### Confirmation

* `promtool` accepts the rules, and `promtool test rules` passes them, including `InsaUnreachable`
  over `LabUnreachable`.
* `amtool check-config` accepts Alertmanager's file; no secret appears in it.
* A test alert sent with `amtool` reaches the owner's mailbox, and its resolution too.
* healthchecks.io shows a ping every 5 minutes; with Alertmanager stopped for 25 minutes the
  owner gets "down", then "up" once it runs again.
* The probes of `insa` and OpenBao succeed; the tailnet policy's tests pass.
* The node exporter's collectors `systemd` and `wifi` succeed, and no series carries `ssid`.

### Implementation (2026-12-04): step 7d-1

The Confirmation above is met with the changes listed in Updates: Discord in place of email,
and no OpenBao probe.

* **Tailnet** (7d-1a): the grant `icmp:*` from `tag:akasha-home` to `akasha-host` and its test
  saved; the console ran the tests. From the home node, `insa` answered 3 pings out of 3, and its
  SSH port stayed closed.
* **Role `home_monitoring`** (PR #133 to #136, after an independent review of the code):
  * blackbox exporter 0.29.1 and its unit `akasha-blackbox-exporter`, on 127.0.0.1:9115;
  * Alertmanager's two receivers, the routes and the three inhibitions;
  * the 11 rules, with `promtool test rules` run by the role on every run;
  * the node exporter's collectors `systemd` and `wifi`, under the static user
    `akasha-node-exp` (see Updates);
  * the role ends by checking the four programs' versions and loaded configurations, the two
    collectors, and that all four listen on 127.0.0.1 only.
* **First runs on the home node** (7d-1e):
  * the dry run, then the real runs; the systemd collector failed until the node exporter ran as
    a static user;
  * then `changed=0` on the next run;
  * the probe of `insa` succeeds (`probe_success` 1);
  * the collectors `systemd` (8 units watched) and `wifi` succeed; the signal was −34 dBm;
  * no series carries `ssid`, `bssid` or `mac_address`;
  * only `Watchdog` firing.
* **Test alert:** `AkashaTestAlert`, sent with `amtool` for 5 minutes, reached the Discord
  channel ("FIRING"), then its "RESOLVED" message came 5 minutes later.
* **The dead man's switch, tested:**
  * Alertmanager was stopped 4 minutes after its last ping;
  * healthchecks.io posted "down" to the channel 20 minutes after that ping (period 5 + grace 15);
  * Alertmanager started again 15 minutes later. The ping came at once, since `Watchdog` was
    waiting, and healthchecks.io posted "up" the same minute;
  * before the test, a ping came every 6 minutes: Alertmanager checks the 5-minute repeat only at
    each group interval (1 minute) (INFERRED from the pings' times). The grace absorbs that delay;
  * so the owner learns of a dead home side within about 20 minutes.
* **Not checked:** whether the home node's `net.ipv4.ping_group_range` admits the blackbox
  exporter's group. If it does, ICMP needs no privilege and `CAP_NET_RAW` could be dropped. The
  capability stays: it is the only one the unit holds, and no host-wide setting changes.

## Updates

* 2026-12-04, from the independent review of the code (step 7d-1d), with the owner's choices:
  * **OpenBao is not probed.** `core`'s firewall admits port 8200 from the bastion only
    (`host_vars/core.yml`, ADR-0047), and tailnet traffic reaches the lab as `10.255.255.1`: the
    probe would never get an answer. Opening the port to `10.255.255.1` is what ADR-0047 rejected,
    and opening it to `os-ctl01` would let a compromised controller reach OpenBao's login. The
    grant `tcp:8200` is dropped, and with it `OpenBaoSealed` and `OpenBaoDown`; open question B22
    keeps the subject.
  * **`InsaUnreachable` waits 1 minute, not 3,** so that it fires before `LabUnreachable` (2
    minutes) when `insa` dies, and inhibits it; a test replays it.
  * **The recipient may differ from the sender** (`home_monitoring_alert_to`, the owner's
    `+akasha` address): Gmail may file a message from an account to itself under Sent only
    (INFERRED; checked by the test alert of step 7d-1e).
  * **The Wi-Fi access point's MAC is dropped too:** every `node_wifi_station_*` series carries it
    as `mac_address`.
  * The rule on certificates is `CertificateExpiring`; it reads the APIs' 14 probes.

* 2026-12-04, before the first run (step 7d-1e), with the owner's choice: **alerts go to
  Discord, not to Gmail.**
  * Alertmanager posts to a webhook of a channel on the owner's private Discord server
    (`discord_configs`, VERIFIED in Alertmanager 0.35.1's documentation and
    `notify/discord/discord.go`). Its URL is the only secret of that path. It is handed to the unit
    by `LoadCredential=` and read with `webhook_url_file` at each notification.
  * healthchecks.io notifies the same channel.
  * There is no app password any more, so the main mailbox is no longer exposed, and nothing
    else is mentioned (no `@mention`).
  * New "Bad": Discord, a third party, receives the alerts' text (alert names, lab node names,
    `10.x` addresses; `insa` appears as `insa`, without its address). A leaked webhook URL lets
    anyone post to the channel but not read it.
  * The title of this ADR still says "by email"; the decision above replaces it.

* 2026-12-04, at the first run (step 7d-1e): **the node exporter runs as a static user.**
  * Its systemd collector failed: dbus-daemon reset every connection ("connection reset by
    peer").
  * A read-only bisection with transient units (`systemd-run` and `busctl`) showed that
    `DynamicUser=yes` alone causes it. Every other hardening setting of the unit keeps the bus
    working.
  * The node exporter now runs as the system user `akasha-node-exp` (no shell, no home), with
    the same hardening plus `RemoveIPC=yes`. The other three units keep `DynamicUser`.
  * The user is not named after the unit. A dynamic user takes the unit's name, and NSS shows it
    while the unit runs. The first try, `akasha-node-exporter`, made `usermod` fail on the running
    process and left no static group.

## More Information

* Alertmanager v0.35.1: `docs/configuration.md` (`smtp_auth_password_file`, `url_file`, the
  webhook's `payload`), `notify/email/email.go`, `notify/webhook/config.go`.
* blackbox exporter v0.29.1: `prober/icmp.go`, `CONFIGURATION.md`.
* node exporter v1.13.1: `collector/systemd_linux.go`, `collector/wifi_linux.go`,
  `collector/hwmon_linux.go`.
* systemd: https://systemd.io/CREDENTIALS/ (`LoadCredential=`, since v247).
* Tailscale grants: https://tailscale.com/kb/1538/grants-syntax (`icmp:*`); policy tests with
  `"proto": "icmp"`.
* healthchecks.io: https://healthchecks.io/pricing/, https://healthchecks.io/docs/http_api/,
  https://healthchecks.io/docs/self_hosted/.
* Google: https://support.google.com/accounts/answer/185833 (app passwords),
  https://support.google.com/mail/answer/22839 (sending limits).
* The watchdog pattern: https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/.
* Gatus: https://github.com/TwiN/gatus (v5.38.0 releases without assets; issues #1626, #1710).
* Rules: node exporter's `docs/node-mixin/alerts/alerts.libsonnet`, awesome-prometheus-alerts.
* Related: ADR-0015, ADR-0022, ADR-0027, ADR-0058, ADR-0059; open questions B20, B21, C3.
