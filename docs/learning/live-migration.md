# How a running VM moves to another computer

A live migration moves a VM from one compute to another while it runs: its programs, memory and
network connections go on, and only a very short pause is seen. It is how a compute is emptied
for maintenance without stopping the services on it.

## The steps

1. **Prepare:** the destination gets ready: the same disk image, the network port (about 10 s).
2. **Copy while it runs:** the disk, then the memory are sent over the network. The VM keeps
   writing, so the pages it changed are sent again, round after round.
3. **Switch:** when little is left, the VM stops for a few tens of milliseconds, the rest is sent,
   and it starts again on the destination. The network then learns where it is now.

In step 4g-2c the server of the K3s cluster moved in about 30 s each way. The cluster's API did
not answer for at most 1.4 s from inside the cluster, and 2.9 s from the laptop, whose path
through the floating IP has to move too. Nothing restarted.

## Why the admin only

Choosing the destination is an operator's decision: it needs to know each compute's free memory.
The destination here has no swap: without enough memory, the computer would kill the largest
program to survive, the other VM already there. So the script checks the memory first and
aborts if it runs short.

## What it does not protect

The memory and disk cross the management network in clear (open question B36): a migration is
done on a network the operator trusts.
