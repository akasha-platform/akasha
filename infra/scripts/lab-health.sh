#!/bin/bash
# Read-only health check of the lab (runbook host-reboot.md, step 8e). Run from the laptop: it
# reads insa through the SSH alias `insa`, the VMs as debian@<lab address> through the tailnet,
# and the home node's Prometheus through `akasha-home`. One line per check, PASS, FAIL or SKIP;
# exits 1 when a check fails. Changes nothing, prints no secret and no tailnet address.
# Right after a start some checks fail until OpenBao is unsealed and the containers' health checks
# have run: unseal, wait five minutes, run it again.
set -u
export LC_ALL=C
S=(ssh -o BatchMode=yes -o ConnectTimeout=5 -o LogLevel=error)
fails=0

# t <name> <detail> <command...>: PASS when the command succeeds.
t() {
  local name=$1 detail=$2
  shift 2
  if "$@"; then echo "PASS $name: $detail"; else echo "FAIL $name: $detail"; fails=$((fails + 1)); fi
}
v() { sed -n "s/^$1=//p" <<<"$2" | head -1; }      # v <key> <text>: the value of a key=value line
ge() { [ -n "$1" ] && [ "$1" -ge "$2" ]; }          # ge <a> <b>: a >= b, false when a is empty
eq() { [ "$1" = "$2" ]; }
http() { [[ $1 =~ ^[23][0-9][0-9]$ ]]; }            # an API answers without credentials: 2xx or 3xx
clean() { [ -z "$1" ] && [ -n "$2" ]; }             # clean <bad list> <count>: none bad, some seen
fresh() { [ "${1%%/*}" = success ] && ge "${1#*/}" 0 && [ "${1#*/}" -le 26 ]; }  # daily backup
on() { "${S[@]}" "$1" bash -s 2>/dev/null; }        # on <host>: runs stdin there; empty if unreachable

# Lines read on every VM; functions for some of them.
COMMON=$(
  cat <<'EOF'
echo "system=$(systemctl is-system-running)"
echo "avail=$(awk '/^MemAvailable/{print int($2 / 1024)}' /proc/meminfo)"
containers() {   # a container is fine when Up, and healthy if it has a health check
  echo "containers=$(sudo docker ps -aq | wc -l)"
  echo "bad=$(sudo docker ps -a --format '{{.Names}} {{.Status}}' | grep -v -E '^[^ ]+ Up [^(]*( \(healthy\))?$' | cut -d' ' -f1 | paste -sd, -)"
}
firewall() {     # the nodes' host firewall (ADR-0065): its boot unit / the input chain's policy
  echo "fw=$(systemctl is-active akasha-firewall.service)/$(sudo nft list chain inet akasha input 2>/dev/null | grep -o 'policy [a-z]*' | cut -d' ' -f2)"
}
backup() {       # backup <unit>: result of the last run / hours since the timer last fired
  local l s
  l=$(systemctl show -P LastTriggerUSec "$1.timer")
  s=$(date -d "$l" +%s 2>/dev/null) || s=0
  echo "backup=$(systemctl show -P Result "$1.service")/$((($(date +%s) - s) / 3600))"
}
EOF
)

# --- insa
h=$(
  on insa <<'EOF'
export LC_ALL=C
for d in router core bastion os-ctl01 os-cmp01 os-cmp02 runner linux2024; do
  echo "$d=$(virsh -c qemu:///system domstate "$d" 2>&1 | head -1 | tr ' ' _)"
done
echo "avail=$(awk '/^MemAvailable/{print int($2 / 1024)}' /proc/meminfo)"
a=""
for n in router core bastion os-ctl01 os-cmp01 os-cmp02 runner; do
  a="$a $(cat "/proc/$(pgrep -f "[g]uest=$n,")/oom_score_adj" 2>/dev/null)"
done
echo "oom=$(echo $a)"
# The VMs' network filters on br-mgmt (ADR-0073), as <filter>:<how many NICs>.
echo "filters=$(virsh -c qemu:///system nwfilter-binding-list 2>/dev/null | awk '$2 ~ /^(clean-traffic|akasha-router-mgmt)$/{print $2}' | sort | uniq -c | awk '{print $2 ":" $1}' | paste -sd' ' -)"
EOF
)
up=0
for d in router core bastion os-ctl01 os-cmp01 os-cmp02 runner; do [ "$(v "$d" "$h")" = running ] && up=$((up + 1)); done
t "insa: lab domains running" "$up of 7" eq "$up" 7
t "insa: linux2024 off" "$(v linux2024 "$h")" eq "$(v linux2024 "$h")" shut_off
t "insa: memory available" "$(v avail "$h") MiB, floor 1536 (ADR-0069)" ge "$(v avail "$h")" 1536
t "insa: OOM order" "$(v oom "$h") for router to runner (runbook host-oom-order.md)" eq "$(v oom "$h")" "300 350 400 440 640 820 1000"
t "insa: network filters" "$(v filters "$h") (ADR-0073)" eq "$(v filters "$h")" "akasha-router-mgmt:1 clean-traffic:3"

# --- router
r=$(on debian@10.10.0.1 <<<"$COMMON
echo \"chrony=\$(chronyc -c tracking | cut -d, -f14)\"")
t "router: system" "$(v system "$r")" eq "$(v system "$r")" running
t "router: time" "chrony $(v chrony "$r")" eq "$(v chrony "$r")" Normal

# --- core
c=$(on debian@10.10.0.12 <<<"$COMMON
backup akasha-openbao-backup")
t "core: system" "$(v system "$c")" eq "$(v system "$c")" running
t "core: OpenBao backup" "$(v backup "$c") (result/hours)" fresh "$(v backup "$c")"

# --- bastion: the APIs through the load balancer, and OpenBao's seal
b=$(
  on debian@10.10.0.10 <<<"$COMMON"$'\n'"$(
    cat <<'EOF'
for p in 5000 8774 9696 9292 8776 8780 9876 443; do
  echo "api$p=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "https://api-int.akasha.internal:$p/" 2>/dev/null)"
done
echo "sealed=$(curl -sS -m 10 https://core.akasha.internal:8200/v1/sys/seal-status 2>/dev/null | python3 -c 'import json, sys; print(json.load(sys.stdin)["sealed"])' 2>/dev/null)"
EOF
  )"
)
t "bastion: system" "$(v system "$b")" eq "$(v system "$b")" running
t "core: OpenBao unsealed" "sealed=$(v sealed "$b") (runbook core.md, \"Unseal\")" eq "$(v sealed "$b")" False

for e in 5000:keystone 8774:nova 9696:neutron 9292:glance 8776:cinder 8780:placement 9876:octavia 443:horizon; do
  t "api: ${e#*:}" "HTTP $(v "api${e%%:*}" "$b")" http "$(v "api${e%%:*}" "$b")"
done

# --- runner (ADR-0068, ADR-0069, ADR-0071)
# shellcheck disable=SC2016 # expanded on the runner
u=$(on debian@10.10.0.13 <<<"$COMMON"$'\n''echo "agent=$(systemctl is-active akasha-agent)"')
t "runner: system" "$(v system "$u")" eq "$(v system "$u")" running
t "runner: CI agent" "$(v agent "$u") (runbook ci-agent.md)" eq "$(v agent "$u")" active

# --- os-ctl01
k=$(
  on debian@10.10.0.11 <<<"$COMMON"$'\n'"$(
    cat <<'EOF'
containers
firewall
backup akasha-mariadb-backup
echo "nonlocal=$(cat /proc/sys/net/ipv4/ip_nonlocal_bind)"
echo "vips=$(ip -4 -o addr show mgmt | grep -c -E ' 10\.10\.0\.10[01]/32 ')"
echo "listen=$(sudo ss -ltnH | awk '{print $4}' | grep -c -E '^10\.10\.0\.(100:(3306|80|443)|101:(80|443))$')"
echo "northd=$(sudo docker exec ovn_northd ovn-appctl -t /run/ovn/ovn-northd.ctl status 2>&1 | head -1)"
for d in nb:Northbound sb:Southbound; do
  s=$(sudo docker exec "ovn_${d%%:*}_db" ovs-appctl -t "/var/run/ovn/ovn${d%%:*}_db.ctl" cluster/status "OVN_${d#*:}" 2>&1)
  echo "${d%%:*}=$(sed -n 's/^Role: //p' <<<"$s")/$(sed -n 's/^Status: //p' <<<"$s")"
done
echo "vg=$(sudo vgs --noheadings -o vg_name cinder-volumes 2>/dev/null | tr -d ' ')"
EOF
  )"
)
t "os-ctl01: system" "$(v system "$k")" eq "$(v system "$k")" running
bad=$(v bad "$k")
t "os-ctl01: containers" "$(v containers "$k") seen; not up or not healthy: ${bad:-none}" clean "$(v bad "$k")" "$(v containers "$k")"
t "os-ctl01: firewall" "$(v fw "$k") (unit/policy, ADR-0065)" eq "$(v fw "$k")" active/drop
t "os-ctl01: nonlocal bind (ADR-0063)" "$(v nonlocal "$k")" eq "$(v nonlocal "$k")" 1
t "os-ctl01: VIPs on mgmt" "$(v vips "$k") of 2" eq "$(v vips "$k")" 2
t "os-ctl01: listeners" "$(v listen "$k") of 5 (3306 on .100; 80 and 443 on both VIPs)" eq "$(v listen "$k")" 5
t "os-ctl01: OVN northd" "$(v northd "$k")" eq "$(v northd "$k")" "Status: active"
t "os-ctl01: OVN NB raft" "$(v nb "$k")" eq "$(v nb "$k")" "leader/cluster member"
t "os-ctl01: OVN SB raft" "$(v sb "$k")" eq "$(v sb "$k")" "leader/cluster member"
t "os-ctl01: Cinder VG" "$(v vg "$k")" eq "$(v vg "$k")" cinder-volumes
t "os-ctl01: memory available" "$(v avail "$k") MiB, floor 1024 (ADR-0055)" ge "$(v avail "$k")" 1024
t "os-ctl01: MariaDB backup" "$(v backup "$k") (result/hours)" fresh "$(v backup "$k")"

# --- computes
for e in os-cmp01:10.10.0.21 os-cmp02:10.10.0.22; do
  n=${e%%:*}
  m=$(on "debian@${e#*:}" <<<"$COMMON
containers
firewall
echo \"brnf=\$(cat /proc/sys/net/bridge/bridge-nf-call-iptables 2>/dev/null)\"")
  t "$n: system" "$(v system "$m")" eq "$(v system "$m")" running
  bad=$(v bad "$m")
  t "$n: containers" "$(v containers "$m") seen; not up or not healthy: ${bad:-none}" clean "$(v bad "$m")" "$(v containers "$m")"
  t "$n: firewall" "$(v fw "$m") (unit/policy, ADR-0065)" eq "$(v fw "$m")" active/drop
  t "$n: bridge netfilter" "bridge-nf-call-iptables=$(v brnf "$m")" eq "$(v brnf "$m")" 1
done

# --- home monitoring: targets down and alerts, by job and name only
p=$(
  "${S[@]}" akasha-home 'curl -s -m 10 --get http://127.0.0.1:9090/api/v1/query --data-urlencode "query=up == 0"; echo; curl -s -m 10 http://127.0.0.1:9090/api/v1/alerts' 2>/dev/null |
    python3 -c '
import json, sys
a, b = sys.stdin.read().split("\n", 1)
alerts = json.loads(b)["data"]["alerts"]
print("down=" + ",".join(sorted("%s/%s" % (r["metric"].get("job", "?"), r["metric"].get("node", "")) for r in json.loads(a)["data"]["result"])))
print("firing=" + ",".join(sorted(x["labels"]["alertname"] for x in alerts if x["state"] == "firing" and x["labels"]["alertname"] != "Watchdog")))
print("watchdog=" + str(any(x["labels"]["alertname"] == "Watchdog" and x["state"] == "firing" for x in alerts)))' 2>/dev/null
)
if [ -z "$p" ]; then
  echo "SKIP home monitoring: akasha-home did not answer"
else
  down=$(v down "$p") firing=$(v firing "$p")
  t "home: targets down" "${down:-none}" eq "$down" ""
  t "home: alerts firing besides Watchdog" "${firing:-none}" eq "$firing" ""
  t "home: Watchdog firing" "$(v watchdog "$p")" eq "$(v watchdog "$p")" True
fi

if [ "$fails" -gt 0 ]; then
  echo "== $fails check(s) failed. Right after a start: unseal OpenBao, wait five minutes, run again."
  exit 1
fi
echo "== all checks passed"
