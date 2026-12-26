---
status: accepted
date: 2026-12-26
decision-makers: dhuy21
---

# The computes boot without KVM's async page faults

## Context and Problem Statement

On 2026-12-26 at 13:54 UTC, during step 4f-2, `os-cmp01` panicked and libvirt restarted it
(`<on_crash>restart</on_crash>`, [ADR-0033](0033-lab-vm-conventions.md)); the restored K3s server and
`k3s-worker-2`, which ran on it, stopped. Its serial console, on `insa`
(`/var/log/libvirt/qemu/os-cmp01-serial.log`), after 14.7 days of uptime:

```
Kernel panic - not syncing: Host injected async #PF in kernel mode
CPU: 5 UID: 42401 PID: 2551255 Comm: bash Tainted: G        W          6.12.121+deb13-cloud-amd64
RIP: 0010:__put_user_4+0x11/0x20
```

`insa` had no OOM in that window. It swaps the lab's memory: 1.6 GiB of its swap in use, `pswpin`
122 417 pages since its boot on 2026-12-11, `swappiness` 60 (Debian's default, a host-wide setting),
342 MiB of `os-cmp02`'s memory and 723 MiB of `os-ctl01`'s in swap. The RAM budget leaves about
3 GiB to the host and the school's desktop ([ADR-0030](0030-ram-budget.md)).

When a guest touches a page that its host swapped out, KVM may send it an *async page fault*:
"this page is on disk, run another task meanwhile". The guest's Linux accepts it only while it runs
user code; in kernel code it panics on purpose (VERIFIED:
[arch/x86/kernel/kvm.c, v6.12](https://github.com/torvalds/linux/blob/v6.12/arch/x86/kernel/kvm.c),
`panic("Host injected async #PF in kernel mode")`, next to `/* Page is swapped out by the host. */`).
The host should not send one in kernel mode; reports of the same panic come from guests that run
KVM themselves, as the computes do ([Cloud Hypervisor #9180](https://github.com/cloud-hypervisor/cloud-hypervisor/issues/9180),
[Proxmox forum, nested PVE](https://forum.proxmox.com/threads/nested-pve-on-pve-host-kernel-panic-host-injected-async-pf-in-kernel-mode.165902/)).

Both computes can panic again at any time, and take every instance on them along.

Goals served (architecture overview §0): a lab stable enough to learn operations on, as a guest on
`insa` ([ADR-0027](0027-guest-on-the-school-host.md)).

## Considered Options

* **`no-kvmapf` on the computes:** a kernel argument of the guest that turns the mechanism off.
* **Locked memory for the lab's VMs** (`<memoryBacking><locked/>`): `insa` no longer swaps them.
* **A lower `swappiness` on `insa`.**
* **Nothing:** accept a panic now and then.

## Decision Outcome

Chosen by the owner on 2026-12-26: **`no-kvmapf` on the computes**, before step 4f-2 goes on.

* The role `os_node_prep` writes `/etc/default/grub.d/akasha-no-kvmapf.cfg` on `os-cmp01` and
  `os-cmp02` (`os_node_prep_nested_hypervisors`), which adds `no-kvmapf` to `GRUB_CMDLINE_LINUX`
  after the image's `10_cloud.cfg` (its console arguments stay), runs `update-grub`, and checks
  that every kernel line of the boot menu has it. `grub-mkconfig` of `grub-common`
  2.12-9+deb13u4, the computes' version, reads `/etc/default/grub.d/*.cfg` in order (VERIFIED).
* It is active from the next boot: each compute is rebooted, one at a time (runbook
  [openstack-deploy.md](../runbooks/openstack-deploy.md), section 9).
* The role `os_node` checks `no-kvmapf` in `/proc/cmdline` of the computes.
* The controller and the other VMs run no VMs and keep the default. The computes have no swap:
  the K3s VMs inside them meet no swapped page.

### Consequences

* Good, because neither branch of the panic can happen: with the argument, the guest never enables
  async page faults (VERIFIED: `kvm_guest_cpu_init` in the same file).
* Good, because it changes only akasha's VMs, is undone by removing one file and rebooting, and
  survives kernel upgrades (each runs `update-grub`, which reads the file again).
* Bad, because while `insa` brings a swapped page back, the compute's vCPU waits instead of running
  another task: a compute slows down when `insa` swaps (INFERRED).
* Bad, because `insa` still swaps the lab's memory; whether it should is a host-wide setting, open
  question B30.
* Compared with the industry: production clouds do not run their computes nested, and keep a
  hypervisor from swapping its guests (memory reserved for the host, `ram_allocation_ratio` 1.0,
  hugepages or locked memory for NFV). Nested labs and CI runners turn async page faults off on a
  node that is a VM, as the reports above do. Locked memory would be stricter than a lab needs: with
  about 26 GiB locked, a lack of memory on `insa` ends in its OOM killer ([ADR-0043](0043-oom-order-of-the-lab-vms.md)),
  which may then reach the school's desktop. A lower `swappiness` is not akasha's to set
  (ADR-0027) and only lowers the odds.

### Confirmation

On each compute after its reboot: a new `boot_id`, `no-kvmapf` and the console arguments in
`/proc/cmdline`, the runbook's node checks, `nova_compute` and `ovn_controller` up; a second run of the
role changes nothing.

## More Information

* `no-kvmapf`: "Disable paravirtualized asynchronous page fault handling"
  ([kernel-parameters.txt, v6.12](https://github.com/torvalds/linux/blob/v6.12/Documentation/admin-guide/kernel-parameters.txt)).
* The same way in a CI tool for nodes that are VMs: [proxmox-actions-runners #33](https://github.com/klponce/proxmox-actions-runners/pull/33).
* Related: ADR-0027, ADR-0030, ADR-0033, ADR-0041, ADR-0043, ADR-0055.
