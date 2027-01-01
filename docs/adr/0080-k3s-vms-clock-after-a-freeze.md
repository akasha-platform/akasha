---
status: accepted
date: 2027-01-01
decision-makers: dhuy21
---

# The K3s VMs' clock: chrony, the router as only source, a step at any update

## Context and Problem Statement

ADR-0029 left the OpenStack instances with their image's time client and the router's address from
Neutron's DHCP. On the K3s VMs that client is systemd-timesyncd. Step 4g-2a paused a worker for
3 minutes: its clock came back 187 s behind, and only a restart of timesyncd fixed it (open question
B33, ADR-0076 Updates). How should the K3s VMs keep their clock right after a pause or a freeze?

Why it matters:

* **Security:** in P5 the pods authenticate to OpenBao with short-lived tokens; ADR-0029 notes its
  60 s leeway. A node 3 minutes late is refused.
* **Operations:** the logs and the timelines of an incident carry the wrong time (step 4g-2a's
  journal).
* **More than `pause`:** a VM frozen from below comes back late in the same way, for example a
  compute whose memory `insa` swapped (open question B30, INFERRED).

What the research found (VERIFIED unless marked):

* QEMU's kvm-clock stops with the vCPUs and resumes where it stopped (`hw/i386/kvm/clock.c`,
  `kvmclock_vm_state_change`). Before a live migration it reads the clock again
  (`kvmclock_pre_save`): the lag after one is about 0.1 s, by QEMU's own comment.
* Nova sets the guest's time only at `unpause`, `resume` and after a cold migration or a resize,
  and only through qemu-guest-agent (`nova/virt/libvirt/driver.py`, `guest.py` `sync_guest_time`,
  stable/2026.1). Not after a live migration, and never for a freeze it did not make.
* Neither timesyncd nor chrony notices a freeze: the error is found at the next poll. timesyncd
  steps any offset of 0.4 s or more but polls every 2048 s after a long stable run
  (`timesyncd-manager.c`, systemd 257). Debian's chrony.conf (`makestep 1 3`) steps only at the
  first three updates after boot, then slews at most 83 ms/s: about 37 minutes for 187 s.
* chrony's FAQ advises `makestep 1 -1` for a "virtual machine which can be suspended and resumed".
* ptp_kvm works in a nested guest only if the compute uses the `tsc` clocksource (Linux v6.12
  `arch/x86/kvm/x86.c`); ADR-0029 already set it aside.
* qemu-guest-agent is read from the instance's stored image properties: an existing VM needs a
  stop and `nova-manage image_property set`, or a rebuild (`nova/objects/image_meta.py`,
  `nova/cmd/manage.py`).

## Considered Options

* **chrony, the router as only source, `makestep 1 -1`, a short poll** (`maxpoll 6` at first, then
  `minpoll 4 maxpoll 4`, Updates)
* **timesyncd with `PollIntervalMaxSec=64`**
* **qemu-guest-agent** (`hw_qemu_guest_agent=yes`), alone or with one of the above
* **Keep timesyncd, restart it by hand after a freeze** (runbook)

## Decision Outcome

Chosen by the owner on 2027-01-01: **chrony on the K3s VMs, the router (`10.20.0.1`) as only source,
polled every 16 s (`minpoll 4 maxpoll 4`), the clock stepped at any update that finds it more than
1 s off (`makestep 1 -1`)**, in the role `vm_chrony` of the playbook `k3s.yml` (tag `time`). It is a
role of its own, not the role `lab_client`: the L1 VMs are not touched (owner's choice).

* Good, because every freeze, a Nova pause or one from below, is corrected by itself within a few
  polls of 16 s, instead of up to 34 minutes (measured in step 4g-2c-0, Updates).
* Good, because the lab keeps one time tool and one source: chrony and the router, as ADR-0029
  and ADR-0036 chose for the L1 VMs; `chronyc` checks the same way everywhere.
* Good, because it is AWS's advice for EC2 (chrony, a local source, `minpoll 4 maxpoll 4`,
  https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configure-ec2-ntp.html). 3 VMs polling every
  16 s add nothing to the router's load.
* Bad, because `makestep 1 -1` also steps backwards if the router's time is wrong by more than
  1 s; a backward step makes the kubelet's lease renewals look older (ADR-0076 Updates). The
  router is the whole lab's source already (ADR-0036).
* Bad, because the packaged chrony.conf is a modified conffile (two lines: the pool off, the
  `makestep`): a chrony update that changes it may wait for a manual `apt` (INFERRED, as for
  `lab_client`, ADR-0029 Updates).
* timesyncd with `PollIntervalMaxSec=` steps at its next poll whatever the history (its spike filter
  never rejects an offset larger than the round-trip delay, VERIFIED), so it bounds the lag more
  tightly; but it is less accurate
  (SNTP, no filtering) and differs from the rest of the lab. qemu-guest-agent fixes a Nova unpause
  at once but nothing else, needs each VM stopped, and gives the compute's root guest-exec.
  Keeping timesyncd is not production practice.

This departs from ADR-0029 for the OpenStack instances that are K3s nodes. ADR-0029 stays as it is
for the L1 VMs; their own `makestep 1 3` and 17-minute polls are open question B35.

### Consequences

* `apt` replaces `systemd-timesyncd` with `chrony` on the three VMs; the router needs no change (it
  serves `10.20.0.0/24`, role `router_time`).
* The role checks every file with `chronyd -p` before writing it (the AppArmor workaround of
  `lab_client`), then that chrony follows the router only, with these settings.
* The runbook's pause test no longer restarts timesyncd.

### Confirmation

Step 4g-2c-0: a dry run, then the real run on worker 2 first, then the others; a second run changes
nothing; each VM follows `10.20.0.1` only; after a pause of 60 s, the offset is below 1 s within
about one poll, with nothing done by hand.

## More Information

* Related: ADR-0029, ADR-0036, ADR-0076, ADR-0079; open questions B30, B33, B35.
* chrony.conf 4.6 (`makestep`, `maxpoll`): https://chrony-project.org/doc/4.6/chrony.conf.html;
  FAQ: https://chrony-project.org/faq.html.

## Updates

* 2027-01-01 (step 4g-2c-0 on the lab, first with `maxpoll 6`): the role on worker 2, then the
  others; a second run changed nothing; each VM on `^* 10.20.0.1`, 1 ns to 46 µs off; K3s unaffected.
  When apt installs chrony it starts once with Debian's pool (`Selected source … 2.debian.pool.ntp.org`)
  until the role restarts it with the router only, seconds later.
* 2027-01-01 (the measure, worker 1 paused 60 s): the clock came back 65.6 s behind and was stepped
  only 369 s after `unpause`, not within one poll. The first sample after it (43 s) made the router
  unselectable ("Can't synchronise: no selectable sources"): chrony drops a source whose samples
  spread more than `maxjitter`, 1 s by default (`sources.c` L952-959, chrony 4.6.1), and drops old
  samples only while at least `minsamples`, 6, are kept (`conf.c` L172, `regress.c` L285). About 5
  new samples had to outweigh the old ones: 5 polls of 64 s. The poll is now 16 s,
  `minpoll 4 maxpoll 4` as AWS (owner's choice), expected about 80 s (INFERRED, measured again).
  `minsamples` was left at its default.
* 2027-01-01 (the measure again, `minpoll 4 maxpoll 4`, worker 1 paused 60 s): 63.5 s behind after
  `unpause`; the router unselectable 11 s later, selected again and the clock stepped 93 s after
  `unpause`, then 0.00 s off. 369 s with 64 s polls; up to 34 minutes with timesyncd, or a restart
  by hand. Kept (owner's choice); `minsamples 3` might halve it (INFERRED, not tried). Open question
  B33 is answered here and removed.
