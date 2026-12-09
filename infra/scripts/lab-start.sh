#!/bin/bash
# Start the lab VMs in order, the router first (runbook host-reboot.md, ADR-0033 Updates).
# Run from the laptop, in the repository: it reaches insa through the SSH alias `insa` and the VMs
# as debian@<lab address> through the tailnet. A VM that already runs is skipped, so the script
# may run again after a stop. It changes nothing on insa but the state of akasha's domains, and
# never starts linux2024. OpenBao stays sealed: unseal it afterwards (runbook core.md), then run
# infra/scripts/lab-health.sh.
set -u
export LC_ALL=C
S=(ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=error)
FLOOR=1536   # MiB that insa keeps available with every VM at its allocation (ADR-0069)
VMS="router:10.10.0.1 core:10.10.0.12 bastion:10.10.0.10 os-ctl01:10.10.0.11 os-cmp01:10.10.0.21 os-cmp02:10.10.0.22 runner:10.10.0.13"

# virsh on insa; its messages come back on stdout. SSH's own errors are dropped: they would show
# insa's tailnet address.
lv() { "${S[@]}" insa "LC_ALL=C virsh -c qemu:///system $* 2>&1" 2>/dev/null; }
die() { echo "STOP: $*"; exit 1; }

state=$(lv domstate linux2024) || die "cannot reach libvirt on insa"
[ "$state" = "shut off" ] || die "linux2024 is '$state'; it stays off while the lab runs (ADR-0030)"

# insa must hold the allocations of the VMs still off and keep its floor.
need=0
for e in $VMS; do
  n=${e%%:*}
  s=$(lv domstate "$n") || die "no domain $n: $s"
  [ "$s" = running ] && continue
  m=$(lv dominfo "$n" | awk '/^Max memory/{print int($3 / 1024)}')
  need=$((need + m))
done
# shellcheck disable=SC2016  # awk's $2 belongs to insa
avail=$("${S[@]}" insa 'awk "/^MemAvailable/{print int(\$2 / 1024)}" /proc/meminfo' 2>/dev/null)
[ -n "$avail" ] || die "cannot read insa's memory"
[ "$avail" -ge $((need + FLOOR)) ] || die "insa has $avail MiB available; the VMs to start need $need MiB plus $FLOOR"
echo "insa: $avail MiB available, $need MiB to start"

for e in $VMS; do
  n=${e%%:*} ip=${e#*:}
  if [ "$(lv domstate "$n")" = running ]; then
    echo "$n: already running"
    continue
  fi
  # After every domain has stopped, libvirtd (which exits when idle) numbers domains from 1
  # again, and systemd keeps the dead scope of every earlier start (<number>-<name>) until insa
  # reboots: a start whose number and name were used before fails with UnitExists. Each attempt
  # takes the next number and leaves one more dead scope, so the attempts needed grow by about
  # one per stop and start of the lab without a reboot of insa (step 8e).
  started=0
  for try in $(seq 20); do
    if out=$(lv start "$n"); then
      started=1
      break
    fi
    case $out in
      *UnitExists*) echo "$n: attempt $try met a stale scope (UnitExists), trying again" ;;
      *) echo "$out"; break ;;
    esac
    sleep 1
  done
  [ "$started" = 1 ] || die "$n did not start (a reboot of insa clears the stale scopes)"
  for _ in $(seq 60); do
    "${S[@]}" "debian@$ip" true 2>/dev/null && break
    sleep 5
  done
  s=$("${S[@]}" "debian@$ip" 'timeout 600 systemctl is-system-running --wait' 2>&1)
  echo "$n: $s"
  # The others depend on the router (gateway, DNS, time) and on core (OpenBao).
  case $n in
    router | core) [ "$s" = running ] || die "$n is not running: see systemctl --failed on it" ;;
  esac
done

echo "next: unseal OpenBao (runbook core.md, \"Unseal\"), wait five minutes, then infra/scripts/lab-health.sh"
