# Keys, tokens and policies

A credential opens one door. Names that look alike are different things:

| Thing | Opens | Lives |
|---|---|---|
| Application credential `tofu-l3` | OpenStack, project `k8s`: create VMs, ports … | stored in OpenBao, no expiry |
| Application credential `k3s-cloud` | the same project, for the cluster: volumes, load balancers | stored in OpenBao, no expiry |
| Transit key `tofu-l3` | nothing by itself: it encrypts the key of L3's state | inside OpenBao, never leaves it |
| Policy `tofu-l3-state` | nothing by itself: the text "may use the Transit key `tofu-l3`" | OpenBao's configuration |
| Token with that policy | OpenBao, for that one use | a shell variable, one hour |
| The admin's token | almost all of OpenBao | a shell variable, one hour |

So holding the credential `tofu-l3` does **not** let anyone decrypt L3's state, and the token does
not let anyone create a VM.

## Why not one admin key for everything

The credential `k3s-cloud` stays inside the cluster, next to applications. Stolen, it can damage the
project `k8s`; an admin's key could destroy the whole cloud. Two separate credentials can also be
revoked one at a time, and OpenStack's logs show which one acted.

## The temporary token

The owner logs in as admin, makes a token that holds one policy, and gives it to one command:

```bash
BAO_TOKEN=$L3_TOKEN tofu apply l3.plan
```

Like a landlord who gives a worker a card for one room, then cancels it. Closing the terminal
forgets the variable, but the token still works until its hour ends: the end of a session
**revokes** the admin's token, and every token made from it dies with it.

Decisions: [ADR-0066](../adr/0066-l2-openstack-resources.md),
[ADR-0067](../adr/0067-l2-state-bucket-encryption-and-credentials.md).
