# Memory alert of `insa`

Design: [ADR-0069](../adr/0069-runner-memory-and-insa-minimum.md). Managed by the Ansible role
`host_memory_alert` (`infra/ansible/playbooks/host.yml`, tag `memory_alert`).

Every 5 minutes `akasha-memory-alert.timer` runs `/usr/local/sbin/akasha-memory-alert` on
`insa`. It reads `MemAvailable` and the memory pressure over the last 5 minutes (PSI `avg300`)
and pings the healthchecks.io check `akasha-insa-memory`, or its `/fail` when:

* `MemAvailable` is below **1 536 MiB**, `insa`'s minimum (ADR-0030, ADR-0069);
* or the pressure `full` reaches **5 %** (every running task stalled on memory: thrashing);
* or the pressure `some` reaches **20 %**;
* or either cannot be read.

healthchecks.io posts to the Discord channel at once (ADR-0060). An `insa` that is down or
offline sends nothing: the post comes after the period plus the grace (about 15 minutes), and
the home node's `InsaUnreachable` fires too. The ping's body, shown in the check's log on
healthchecks.io, names the values. A normal run leaves no line in `insa`'s journal; a `/fail`
leaves a warning, a failed ping an error.

## Alert: `akasha-insa-memory` is down

- **Symptom:** Discord: "akasha-insa-memory is DOWN".
- **Impact:** `insa` is short of memory: the VMs slow down as the host swaps, and the kernel may
  kill a VM's QEMU process, the runner first (ADR-0043, ADR-0069).
- **Diagnosis:** the last ping's body on healthchecks.io, then on `insa`:

  ```bash
  ssh -o LogLevel=error insa 'grep -E "MemTotal|MemAvailable|SwapFree" /proc/meminfo; cat /proc/pressure/memory; journalctl -u akasha-memory-alert -n 5 -o cat --no-pager'
  ssh -o LogLevel=error insa 'for d in $(virsh -c qemu:///system list --name); do p=$(pgrep -f "guest=$d," | head -1); printf "%-10s %6s MiB\n" "$d" $(( $(awk "/VmRSS/{print \$2}" /proc/$p/status) / 1024 )); done'
  ssh -o LogLevel=error insa 'ps -eo rss=,user=,comm= --sort=-rss | head -10'
  ```

  An empty body or "cannot read the memory" is a fault of the script, not of the memory.
- **Mitigation:** find what grew. A school session on the desktop or a process of the school's
  is theirs: tell the owner, never stop it (ADR-0027). For akasha: stop the runner first
  (`virsh -c qemu:///system shutdown runner`, once it exists), then lower the load of the
  Kubernetes guests.
- **Escalation:** if the host swaps hard, the owner decides which VM to shut down; the OOM order
  (runbook [host-oom-order.md](host-oom-order.md)) is the kernel's last resort.

## Once: the check and the private file

In the healthchecks.io project of ADR-0060: **Add Check**, name `akasha-insa-memory`, period
**5 minutes**, grace **10 minutes**, the Discord integration on. Then, on the laptop, the ping
URL goes straight into the private file, read without echo; never paste it in a chat:

```bash
f=~/akasha-private/host_memory_alert.yml; test ! -e "$f" && (umask 077
  read -rs -p 'Ping URL of akasha-insa-memory: ' hc; echo
  printf 'host_memory_alert_healthchecks_url: %s\n' "$hc" > "$f") && grep -c '^host_memory_alert_healthchecks_url: https://hc-ping[.]com/' "$f"   # 1
```

Then back up the laptop (runbook `backups.md`, "Back up"): the new private file is in
`~/akasha-private`.

## Install or change it

`-K`: `sudo` on `insa` asks for its password. The real run reloads systemd on `insa`
(`daemon-reload`) to load the new units, then runs the script and the service once; it fails
unless `insa` is above the minimum and healthchecks.io got the ping.

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/host.yml -K --tags memory_alert --check --diff -e "@$HOME/akasha-private/host_memory_alert.yml"
uv run --locked ansible-playbook playbooks/host.yml -K --tags memory_alert -e "@$HOME/akasha-private/host_memory_alert.yml"   # a second run: changed=0
cd ../..
```

## Check

```bash
ssh -o LogLevel=error insa 'systemctl list-timers akasha-memory-alert.timer --no-pager; systemctl show -P Result akasha-memory-alert.service; journalctl -u akasha-memory-alert --since -1h -o cat --no-pager | wc -l'
# the next run within 5 minutes; success; 0 lines in the last hour while all is well
```

healthchecks.io shows the check "up" with a ping every 5 minutes.

## Test the alert path (memory untouched)

One run with a minimum no host reaches stands for a host short of memory:

```bash
ssh -o LogLevel=error -t insa 'sudo /usr/local/sbin/akasha-memory-alert --min-mib 999999'   # <4>MemAvailable ... (minimum 999999) ...: fail sent
```

Discord gets "down" at once; the next scheduled run (within 5 minutes) sends a ping and Discord
gets "up". `sudo systemctl start akasha-memory-alert` sends it at once.

## Turn it off

Pause the check on healthchecks.io first (otherwise it posts "down"), then on `insa`
`sudo systemctl disable --now akasha-memory-alert.timer`. To remove it:

```bash
ssh -o LogLevel=error -t insa 'sudo systemctl disable --now akasha-memory-alert.timer && sudo rm -r /etc/systemd/system/akasha-memory-alert.timer /etc/systemd/system/akasha-memory-alert.service /usr/local/sbin/akasha-memory-alert /etc/akasha/memory-alert && sudo systemctl daemon-reload'
```
