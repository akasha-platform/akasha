# Network filters on `br-mgmt`

Design: [ADR-0073](../adr/0073-anti-spoofing-on-br-mgmt.md). The router, the bastion, `core` and
the runner can send on `br-mgmt` only with their own addresses. From the laptop, in one shell:

```bash
lv() { ssh -o LogLevel=error insa "LC_ALL=C virsh -c qemu:///system $*"; }
nic() { lv "dumpxml $1 --xpath \"//interface[mac/@address='$2']\""; }    # the VM's NIC, as it runs now
lv nwfilter-binding-list     # router akasha-router-mgmt; bastion, core, runner clean-traffic
```

| VM | MAC address on `br-mgmt` | filter | `IP` |
|---|---|---|---|
| router | `52:54:00:0a:00:01` | `akasha-router-mgmt` | `10.10.0.1`, `10.20.0.1`, `10.255.255.2` |
| bastion | `52:54:00:0a:00:0a` | `clean-traffic` | `10.10.0.10` |
| `core` | `52:54:00:0a:00:0c` | `clean-traffic` | `10.10.0.12` |
| runner | `52:54:00:0a:00:0d` | `clean-traffic` | `10.10.0.13` |

## The router's filter

```bash
cd ~/Documents/dev/Projets/akasha/infra/ansible
uv run --locked ansible-playbook playbooks/host.yml -K --tags nwfilter --check --diff \
  -e "@$HOME/akasha-private/host_firewall.yml" -e "@$HOME/akasha-private/host_memory_alert.yml"
```

Then without `--check --diff`, and a second time (`changed=0`). It must be defined before the
router starts with it, else the router does not start. A changed filter acts on the running
router at once.

## On and off, without a restart

Both last until the VM stops; its definition (OpenTofu) decides at the next start.

```bash
# on: the runner
F="<filterref filter='clean-traffic'><parameter name='IP' value='10.10.0.13'/></filterref>"
nic runner 52:54:00:0a:00:0d | sed "s#</interface>#$F</interface>#" | lv update-device runner /dev/stdin --live
# on: the router
F="<filterref filter='akasha-router-mgmt'><parameter name='IP' value='10.10.0.1'/><parameter name='IP' value='10.20.0.1'/><parameter name='IP' value='10.255.255.2'/></filterref>"
nic router 52:54:00:0a:00:01 | sed "s#</interface>#$F</interface>#" | lv update-device router /dev/stdin --live
# off: any of them, always from a fresh dump
nic router 52:54:00:0a:00:01 | sed '/<filterref/,/<\/filterref>/d' | lv update-device router /dev/stdin --live
```

## Check

A forged address gets no answer. The target is `core`, or the bastion (`10.10.0.10`) when the VM is
`core` itself. **Take a new unused address each time** (`10.10.0.80`–`.99`): the target remembers
the MAC address of the last VM that used it, and its answers then go there.

```bash
forge() {   # forge <VM's address> <target> <unused address>
  ssh -o LogLevel=error "debian@$1" "d=\$(ip -o route get $2 | sed -n 's/.* dev \([^ ]*\).*/\1/p')
    sudo ip addr add $3/32 dev \$d
    echo \"forged: \$(ping -q -c 3 -W 1 -I $3 $2 | grep received)\"
    sudo ip addr del $3/32 dev \$d
    echo \"own:    \$(ping -q -c 3 -W 1 $2 | grep received)\""
}
forge 10.10.0.13 10.10.0.12 10.10.0.91    # without the filter: 3 and 3 received; with it: 0 and 3
```

`lab-health.sh` counts the bindings, not the rules. `nft flush ruleset` on `insa`, or Debian's
`nftables.service`, removes the rules and leaves the bindings. The rules themselves:

```bash
ssh -t -o LogLevel=error insa "sudo nft list table bridge nat | grep -c 'jump libvirt-I-'"    # 4
```

Fewer: `sudo systemctl restart libvirtd` on `insa` installs them again; the VMs keep running.

## Keep it: OpenTofu, one VM at a time

The apply **restarts** the VM (runbook [opentofu-l0.md](opentofu-l0.md)). Order: runner, bastion,
router, `core`; unseal OpenBao after `core` ([core.md](core.md)).

```bash
lv nwfilter-dumpxml akasha-router-mgmt | head -1    # before the router: it is defined
tofu plan -target=module.runner -out=l0.plan        # libvirt_domain.this, filter_ref added; maybe the
                                                    # local libvirt_cloudinit_disk.seed (A23)
tofu apply l0.plan; rm -f l0.plan
lv domstate runner; lv nwfilter-binding-list        # running, and its binding listed
```

**Always look at `domstate`**: when the VM fails to start, the provider only warns, and the next
plan is empty. Then `lv start <vm>`, again if it says `UnitExists` (`infra/scripts/lab-start.sh`).

## A VM lost its network

Take the filter off as above: `virsh` runs on `insa`, reached without the router. For good: remove
`filter` from the VM's `interfaces` and apply.
