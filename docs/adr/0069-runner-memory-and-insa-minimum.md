---
status: accepted
date: 2026-12-09
decision-makers: dhuy21
---

# insa's memory minimum becomes 1.5 GiB for a 512 MiB runner, with an alert on insa's memory

## Context and Problem Statement

ADR-0068 puts the CI agent on a dedicated VM `runner` of 1 GiB, created "once insa's memory
allows it" (ADR-0030). Since 2026-12-04 at least 2 GiB of `insa` must stay free (ADR-0061); by
plan 2093 MiB stay free. Where does the runner fit, and how large is it?

Measured on 2026-12-08 and 2026-12-09 (read-only):
* `insa`: MemTotal 31 839 MiB, MemAvailable 11 731 MiB. The QEMU processes' RSS: router 602,
  `core` 709, bastion 765, os-ctl01 9 294, os-cmp01 3 169, os-cmp02 3 301 MiB. If the two
  computes grow to their allocation (4 613 and 4 481 MiB more), **2 634 MiB stay free** (worst
  case, one sample).
* On the bastion, `tofu providers schema` with the OpenStack provider 3.5.1 loads the whole
  provider: **75 MiB** peak RSS for `tofu` and the provider together, no swap-in. A real plan
  also holds the state, the graph and the API responses: 100–200 MiB for L2 (INFERRED).
* A small VM costs about 100 MiB more than its allocation: QEMU's overhead was 103 MiB for the
  512 MiB router at ADR-0030's gate, and the router and `core` still show about 90 MiB. A
  512 MiB runner would take about 610 MiB, leaving about **2 020 MiB**: below 2 GiB
  (ESTIMATED). A 1 GiB runner would leave about 1 510 MiB.
* The owner confirmed on 2026-12-09 that nobody uses `insa`'s desktop. The minimum's main
  purpose (ADR-0030) was to absorb a desktop session, updates and `/tmp` on top of the
  measured idle use.
* Nothing alerts on `insa`'s memory today: the home node's rules watch only os-ctl01's
  `MemAvailable` (`ControllerMemoryLow`), and `insa` runs no exporter, since akasha opens no
  listening service there (ADR-0027). ADR-0016 had planned PSI alerts for the host.

## Decision Drivers

* The runner stays apart from the bastion and its Kolla and Ansible keys (ADR-0068).
* A minimum the owner sets, checked by measurement before a VM is added (ADR-0030).
* A thinner margin needs a signal: the owner must know when `insa` runs short.
* akasha's VMs give way before the school's processes, and the cheapest VM goes first
  (ADR-0043).

## Considered Options

* A 384 MiB runner with swap inside the guest; the minimum stays 2 GiB (about 2 150 MiB free).
* A 512 MiB runner and a minimum of 1.5 GiB (about 2 020 MiB free, about 490 above it).
* A 1 GiB runner and a minimum of 1 GiB (about 1 510 MiB free).
* A 512 MiB runner and a smaller bastion (768 → 640 MiB): Kolla-Ansible's peaks there were
  never measured.
* The agent on the bastion: no memory, but next to the Kolla and Ansible keys.
* A VPS: the state's credentials and the lab's credentials outside the lab, for no memory
  problem the lab cannot solve.

## Decision Outcome

Chosen by the owner on 2026-12-09: **a 512 MiB runner and a minimum of 1.5 GiB**.

* **The minimum** of ADR-0030 becomes **1.5 GiB** (1 536 MiB), checked the same way: by
  measurement, each VM counted at its allocation plus its measured overhead.
* **The runner**: 512 MiB, 1 vCPU on the E-cores, 20 GiB disk, on `br-mgmt` only at
  `10.10.0.13`, with a 512 MiB swap file inside the guest. Each `tofu` job runs with a memory
  limit (`MemoryMax`, ADR-0068's sandbox).
* **An alert on insa's memory comes first.** Before the runner is created, a timer `akasha-*`
  on `insa` reads `MemAvailable` and the memory pressure (PSI) and reports to healthchecks.io
  (ADR-0064's path to Discord): a failure ping when memory falls below the minimum or the
  pressure stays high, a success ping otherwise, so that a stopped timer alerts too. It opens
  no port. Its thresholds and code are planned in their own step.
* **The OOM order** (ADR-0043): the runner first, as the cheapest VM to lose.

  | VM | runner | os-cmp02 | os-cmp01 | os-ctl01 | bastion | core | router |
  |---|---|---|---|---|---|---|---|
  | `oom_score_adj` | **1000** | **855** | **710** | **540** | 500 | 400 | 300 |

  Each step must exceed the weight, at full allocation and in thousandths of RAM plus swap
  (about 55.7 GiB), of the VM that should die later: about 137 for a compute and about 164
  for os-ctl01 at 9 216 MiB (INFERRED from ADR-0043's 146 at 8 192 MiB). The steps are 145,
  145, 170 and 40.
* **The runner's firewall openings** come with the steps that use them: OpenBao on `core` with
  the runner's identity (step 3d-4), the OpenStack API VIPs with the plans and applies of
  `main` (step 3d-6). The router already lets `br-mgmt` reach the Internet.

### Consequences

* Good, because the runner keeps ADR-0068's isolation, and the measured peak of `tofu` with the
  provider fits a 512 MiB guest several times.
* Good, because `insa`'s memory gets an alert, which ADR-0016 had planned and nobody had built.
* Good, because an OOM on `insa` kills the runner first: a job is rerun, a compute's
  instances are not.
* Bad, because a school session on `insa`'s desktop now has about 1.5 GiB less room before the
  host swaps; the alert tells, it does not prevent.
* Bad, because the figures are one sample: the gate is measured again before the runner is
  created.
* Bad, because a runner killed during an apply may leave the state's lock in S3
  (`tofu force-unlock`) and a partly applied plan, which the next plan shows.
* Bad, because the OOM steps are close to the weights (8 thousandths, about 450 MiB, above a
  compute's): resizing a VM means checking them again.

### Confirmation

* Before the runner is created: the alert reports a success, then a failure when its
  threshold is raised above `MemAvailable` for a test; the gate measured again leaves at least
  1 536 MiB with the runner counted at 512 MiB plus 103 MiB of overhead. Otherwise the step
  stops.
* After: each QEMU process has its value, and their `oom_score` falls from the runner to
  os-cmp02, os-cmp01, os-ctl01, the bastion, `core` and the router; the runner's RSS and
  `insa`'s `MemAvailable` are measured with all VMs running (open question A25).

## More Information

Related: ADR-0016, ADR-0027, ADR-0030, ADR-0043, ADR-0061, ADR-0064, ADR-0068.

## Updates

* 2026-12-09 (P3 step 3d-3b done, runbook [host-memory-alert.md](../runbooks/host-memory-alert.md)):
  the role `host_memory_alert` runs on `insa`. The owner chose a run every 5 minutes (as
  `core`'s heartbeat) to keep the traffic on the school's network low, so the pressure
  thresholds apply to PSI's `avg300`, which covers the interval. The check
  `akasha-insa-memory` has a period of 5 minutes and a grace of 10, with the Discord
  integration.
  * First run: `MemAvailable` 11 543 MiB, pressure `some` and `full` 0.00 %, ping sent; a
    second run changed nothing.
  * Alert path: `--min-mib 999999` sent `/fail` and Discord got "down"; the service started
    right after sent a ping and Discord got "up". The unit's journal held no line after half an
    hour of normal runs.
  * The first real run stopped at its last check: an unquoted `: ` in the assert's pattern made
    YAML read a mapping. Every earlier task had run; the pattern is now quoted (#176).
* 2026-12-09 (P3 step 3d-3c done): the VM `runner` exists, with its playbook `runner.yml`, the
  name `runner.akasha.internal` and the new OOM order.
  * **The OOM values changed before they were applied.** An independent review found that the
    steps above (145, 145, 170) held only while `insa`'s RAM plus swap stayed above about
    53.7 GiB, and the 25 GiB swap partition is the school's. The owner chose wider steps:
    runner **1000**, os-cmp02 **820**, os-cmp01 **640**, os-ctl01 **440**, bastion **400**,
    `core` **350**, router 300. They hold while RAM plus swap stays above about 45.6 GiB.
    Read on `insa`: `oom_score` router 873, `core` 907, bastion 942, os-ctl01 1068, os-cmp01
    1130, os-cmp02 1252, runner 1336.
  * **The gate, measured again** with every lab VM counted at its allocation plus its own
    overhead from ADR-0030 (the review found that the first estimate missed the overhead of
    the VMs still growing): **1 739 MiB** stay free in the worst case with the runner counted
    at 512 + 103 MiB, 203 above the minimum; `SwapTotal` 25 182 MiB. After the apply, with the
    runner's real RSS: **1 746 MiB**, memory pressure 0.
  * L0: the plan added the four resources of `module.runner` only; a second plan showed no
    change; no AppArmor denial; the host key matched the serial console. `runner.yml` ran
    twice (23 changes, then 0). On the runner, idle: 108 MiB used, 356 MiB available, 512 MiB
    of swap. Its QEMU process: 566 MiB RSS.
  * `infra/scripts/lab-health.sh` checks seven domains, the minimum of 1 536 MiB, the new OOM
    order and the runner's state; every check passed. `lab-start.sh` starts the runner last.
* 2026-12-14 (P3 step 3d-7): **open question A25 answered**, after the agent's first three
  applies (2026-12-12 and 14) and its plans since the runner's boot on 2026-12-11:
  * a job's peak under `MemoryMax=300M`: applies 55.9 to 57.9 MiB, plans 64 to 146 MiB (138.3
    MiB for the first job after a night idle, INFERRED: the binaries read again into the page
    cache, which the unit's peak counts);
  * in the runner since its boot: no OOM kill, 628 pages swapped out and 13 in, memory pressure
    `full` 0.22 s in all; idle, 129 MiB used and 334 MiB available of 464;
  * on `insa`: the runner's QEMU peaked at 601 MiB RSS (`VmHWM`), within the 512 + 103 MiB the
    gate counts; `MemAvailable` 12 823 MiB with every lab VM running, no swap used.
  The 512 MiB hold for L2. The applies of L3 (P4) are measured again in P4's Confirmation.
