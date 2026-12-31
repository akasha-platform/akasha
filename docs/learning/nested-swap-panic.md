# Why a compute panicked: swap, async page faults and VMs inside VMs

The lab has three levels. A K3s VM runs inside a compute, which is itself a VM on `insa`:

```
insa (Linux + KVM)                 level 0: the real machine, 31 GiB, with swap
└── os-cmp01 (Linux + KVM)         level 1: a VM that runs VMs (a "nested" hypervisor)
    ├── k3s-server-1               level 2
    └── k3s-worker-2               level 2
```

## Swap

When `insa` runs short of RAM, it writes pages that nobody used for a while to its swap disk, and
gives that RAM to someone else. Pages of a VM's memory are pages like any other: on 2026-12-26
`insa` held 1.6 GiB of the lab's VMs in swap. When the VM touches such a page again, `insa` must
read it back from disk first, which takes milliseconds.

## Async page faults

Waiting milliseconds with the whole vCPU stopped is a waste. So KVM can tell the guest: "this page
is on disk; run another task meanwhile, I will tell you when it is back". This message is an *async
page fault*. The guest's Linux puts the task that needs the page to sleep and runs another one.

That only works while the guest runs a program (user code). If the guest is inside its own kernel,
it cannot simply switch task in the middle, so Linux refuses: it panics on purpose with
`Host injected async #PF in kernel mode`. A host is not supposed to send the message then; with VMs
inside VMs it sometimes does.

## What happened

`os-cmp01`'s kernel was copying data for a `bash` process when `insa` sent the message. It
panicked, libvirt restarted it, and both K3s VMs inside it stopped at once, as if unplugged.

## The fix, and its price

The kernel argument `no-kvmapf` tells the compute's Linux to refuse async page faults from the
start. When `insa` reads a page back, the compute's vCPU now just waits: slower for a moment, never
a panic. Only the computes get it, because only they run VMs ([ADR-0078](../adr/0078-computes-without-kvm-async-page-faults.md)).

`insa` still swaps. Whether it should swap the lab less is a setting of the whole machine, which
belongs to the school (open question B30).
