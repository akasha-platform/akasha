# From the laptop to the lab

The lab's machines do not run Tailscale and cannot be reached from the Internet. Only `insa` is in
both worlds, so it is the gate:

```
laptop ── Tailscale, over the Wi-Fi ──► insa ──► router ──► 10.10.0.x (bastion, core, os-ctl01 …)
                                                       └──► 10.20.0.x (floating IPs of the VMs)
```

## Three kinds of addresses

| Range | Belongs to |
|---|---|
| `100.x.x.x` | the Tailscale network: one address per device |
| `10.10.0.x`, `10.20.0.x` | the lab: management network, and OpenStack's external network |
| `192.168.10.x` | the K3s VMs, inside OpenStack; not reachable from the laptop directly |

## Who does what on the laptop

1. **`/etc/hosts`** is only a phone book: `api.akasha.internal` = `10.10.0.101`. It does not choose
   the way.
2. **Linux's routing table** chooses the door: `10.10.0.x` goes out by `tailscale0`. `tailscaled`
   wrote that route, because `insa` advertised the range and the owner approved it.
3. **`tailscale0`** is a virtual network card, the door itself.
4. **`tailscaled`** chooses the machine: the range belongs to `insa`, so it encrypts the packet for
   `insa` and sends it through the Wi-Fi. A bad Wi-Fi therefore slows the lab too.

`insa` then replaces the sender's address by `10.255.255.1` (masquerading): every firewall of the
lab sees the laptop under that address.

See it: `getent hosts api.akasha.internal`, then `ip route get 10.10.0.101 | grep -o 'dev [a-z0-9]*'`.

Decisions: [ADR-0008](../adr/0008-host-networking-and-access.md),
[ADR-0028](../adr/0028-lab-edge-router-debian.md).
