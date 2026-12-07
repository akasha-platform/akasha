---
status: accepted
date: 2026-12-07
decision-makers: dhuy21
---

# `core` sends a heartbeat of OpenBao's seal state to healthchecks.io

## Context and Problem Statement

OpenBao on `core` seals itself at every restart and stays sealed until the owner gives it two
unseal shares (ADR-0011, ADR-0045). Nothing watches that state (open question B22):
* port 8200 on `core` admits the bastion only (ADR-0047), so neither the home node's Prometheus
  (ADR-0059) nor Kolla's blackbox exporter on `os-ctl01` can read `sys/health`;
* `core`, the router and the bastion run no exporter: the home node scrapes the OpenStack nodes
  only;
* a seal shows when the bastion, Kolla or OpenTofu next needs OpenBao, or when
  `infra/scripts/lab-health.sh` runs (on demand, step 8e).

P3 manages the cloud's resources with OpenTofu, whose state keys come from OpenBao (ADR-0032).
B22 was to be settled before P3.

OpenBao's `GET /v1/sys/health` needs no token and answers `200` when initialised, unsealed and
active, `429` on a standby, `501` when not initialised and `503` when sealed (VERIFIED: OpenBao
`website/content/docs/api/system/health.mdx`). On `core` it is reachable without TLS on the
loopback listener `127.0.0.1:8200` (role `openbao`).

## Decision Drivers

* A seal, an OpenBao that does not answer and a dead `core` all reach the owner, on the channel
  of ADR-0060 (Discord).
* No new listening port and no firewall change on `core`, the secrets' VM (ADR-0047).
* Independent of the home node's link, which drops at times (open question B21).
* Reuse what exists: healthchecks.io as dead man's switch (ADR-0060), the ping pattern of the
  backup roles (ADR-0062).

## Considered Options

* **A. `core` sends the heartbeat**: a timer on `core` reads `sys/health` on the loopback every
  5 minutes and pings a healthchecks.io check, or its `/fail`.
* **B. The bastion sends it**: the same check from the bastion, which may already reach port
  8200.
* **C. The home node's Prometheus probes `sys/health`**: port 8200 opened on `core` to the home
  node, a blackbox probe and an alert rule.
* **D. Keep it unwatched**: `lab-health.sh` on demand only.

## Decision Outcome

Chosen by the owner on 2026-12-07: **A**, in a new role `openbao_heartbeat` run by `core.yml`
(tag `heartbeat`).

* A timer starts `akasha-openbao-heartbeat` 2 minutes after boot, then every 5 minutes. The
  script reads `http://127.0.0.1:8200/v1/sys/health` (5-second timeout):
  * `200`: a ping to the check;
  * anything else (`503` sealed, `000` no answer, …): a ping to `/fail`, whose body names the
    code, so healthchecks.io notifies at once.
* No ping arrives when `core` or its network is down: healthchecks.io notifies after the period
  plus the grace.
* The check `akasha-openbao-unsealed`: period 5 minutes, grace 10 minutes, the Discord
  integration of ADR-0060.
* The ping URL is a secret: it comes from a private file
  (`-e "@$HOME/akasha-private/openbao_heartbeat.yml"`), lives on `core` in a root-only file and
  reaches curl on stdin (`-K -`), never on a command line.

### Consequences

* Good, because a seal is reported within 5 minutes and a dead `core` within about 15, without
  any inbound port.
* Good, because the alert path does not cross the home link, and healthchecks.io keeps its own
  history of the state.
* Good, because OpenBao itself is only read, on an endpoint without authentication.
* Bad, because every planned restart of `core` (a lab start, an OpenBao restart) notifies
  "down" until the unseal, then "up": deliberate, it reminds the owner to unseal.
* Bad, because healthchecks.io learns the address the lab leaves the Internet from, every 5
  minutes (INFERRED: the school's NAT, as for the S3 backups).
* Bad, because a seal and an OpenBao that does not answer look alike: only the code in the
  ping's body tells them apart.
* Bad, because one more check of healthchecks.io's free plan (20 checks) is used.

### Confirmation

* The role's dry run, then its run: `failed=0`; a second run reports `changed=0`.
* healthchecks.io shows a ping every 5 minutes.
* The alert path, without sealing OpenBao (owner's choice): one run of the script against a
  closed port sends `/fail` (code `000`) and Discord gets "down"; the next scheduled run sends
  a ping and Discord gets "up".

## Updates

* 2026-12-07 (B22-4): **confirmed.**
  * The role's dry run, then its run (`changed=5`, `failed=0`) and a second run (`changed=0`).
    The timer runs every 5 minutes; the first runs reported `sys/health HTTP 200: ping sent`
    and the check went "up".
  * The alert path: one run against `127.0.0.1:1` reported `sys/health HTTP 000: fail sent`;
    healthchecks.io turned the check "down" at once and Discord got "is DOWN", with
    `sys/health HTTP 000` as the last ping's body. The next scheduled run sent `200` and Discord
    got "is UP", 4 minutes 38 seconds later.

## More Information

* OpenBao `sys/health`:
  https://github.com/openbao/openbao/blob/main/website/content/docs/api/system/health.mdx
* healthchecks.io pings and `/fail`: https://healthchecks.io/docs/http_api/
* Related: ADR-0011, ADR-0045, ADR-0047, ADR-0059, ADR-0060, ADR-0062; open questions B21, B22.
