# A node that hangs is not a node that dies

In step 4e-3 a worker was cut like a power failure; in step 4g-2a it was frozen
(`openstack server pause`): its processors stop, its memory, disk and network port stay. Nothing
tells the rest of the lab that it is gone; each part finds out on its own, at its own pace.

## Who notices, and when

| Who | How it notices | When (step 4g-2a) |
|---|---|---|
| OVN's load balancer | its health check (a TCP connection to the node every 5 s) fails 3 times | 21 to 27 s |
| Kubernetes | the node's kubelet stops renewing its lease (every 10 s); after 50 s the controller marks the node `Unknown` and its pods not ready | 42 s |
| Kubernetes, later | the pods are evicted 300 s after `Unknown` | not reached (3 minutes) |
| The home node | `TargetDown` after 5 minutes without its node exporter | not reached |

Before the load balancer noticed, the requests it sent to the frozen node failed: 7 of 151. A power
failure is seen sooner, because the node's port leaves the network with it.

## When it runs again

The node believes no time has passed. Its connections to the server were closed meanwhile, so for
a few seconds it dials again and reads the cluster's state from the start, in which its own pods are
still "not ready". With `externalTrafficPolicy: Local` it drops the load balancer's requests until
its kubelet sets them ready: 2 requests failed in step 4g-2a.

## Why its clock is late

The VM's clock (kvm-clock) stops with its processors, so it comes back late by the time it was
frozen: 187 s. Nothing fixes it at once: Nova would set the time through qemu-guest-agent, which the
VMs do not run, and timesyncd asked the router for the time only every 34 minutes. Since ADR-0080
the nodes run chrony, asking every 16 s and allowed to jump the clock at any time: after a pause of
60 s it was right again 93 s later by itself. Not at the first answer: a sample 63 s away from the
previous ones looks like noise to chrony, which waits until a few new samples agree.
