"""Live-migrate one instance to a compute and watch it (ADR-0074 Updates, step 4g-2c).

Runs on the bastion, as `akasha`, in a Kolla session (runbook k3s.md, "Live-migrate the server"):

    OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml mise exec -- uv run --locked \
      python ~/akasha/infra/scripts/live_migrate.py <server-uuid> <os-cmp01|os-cmp02> [max-seconds]

1. Refuses to start unless the destination's MemAvailable minus the instance's QEMU RSS on its
   source is at least GO_MIB: the computes have no swap, and their OOM killer would take the
   largest QEMU, the worker already there.
2. Starts the live migration (microversion 2.30, block_migration auto, the host checked by the
   scheduler: no force) and prints the commands to abort it by hand.
3. Every second prints the migration's progress and the destination's MemAvailable, read over SSH.
   Aborts the migration if MemAvailable falls below MIN_MIB, if it cannot be read MAX_BLIND times in
   a row (fail-closed), or after max-seconds (default 300); retries a failed abort once. An error of
   the API or of SSH is printed and the watch goes on.
4. Prints where the instance is at the end and the migration's final status: `--wait` of the CLI
   says "Complete" even after a failure.
"""

import subprocess
import sys
import time

import openstack

GO_MIB = 300
MIN_MIB = 250
MAX_BLIND = 3
IPS = {"os-cmp01": "10.10.0.21", "os-cmp02": "10.10.0.22"}


def ssh(ip, command):
    """The output of a command run on a node, or None if SSH fails or hangs."""
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "LogLevel=error", "-o", "ConnectTimeout=3", "debian@" + ip, command],
            capture_output=True, text=True, timeout=10, check=False)
    except subprocess.TimeoutExpired:
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def mem(ip):
    """The node's MemAvailable in MiB, or None."""
    out = ssh(ip, "awk '/MemAvailable/ {print int($2 / 1024)}' /proc/meminfo")
    return int(out) if out and out.isdigit() else None


def rss(ip, server_id):
    """The RSS in MiB of the instance's QEMU on a compute, or None."""
    out = ssh(ip, "sudo sh -c 'd=$(docker exec nova_libvirt virsh domname " + server_id + ");"
                  " p=$(pgrep -f \"guest=$d,\" | head -1);"
                  " awk \"/VmRSS/ {print int(\\$2 / 1024)}\" /proc/$p/status'")
    return int(out) if out and out.isdigit() else None


def pct(total, remaining):
    if not total or remaining is None:
        return "-"
    return f"{(total - remaining) * 100 // total}%"


def main():
    server_id, dest = sys.argv[1], sys.argv[2]
    max_s = int(sys.argv[3]) if len(sys.argv) > 3 else 300
    ip = IPS[dest]
    c = openstack.connect(cloud="kolla-admin-internal")
    srv = c.compute.get_server(server_id)
    source = srv.compute_host
    if source == dest:
        sys.exit(f"{srv.name} is already on {dest}")
    m0, r0 = mem(ip), rss(IPS[source], server_id)
    print(f"before: {srv.name} {srv.status} on {source} (QEMU RSS {r0} MiB); {dest} MemAvailable {m0} MiB",
          flush=True)
    if m0 is None or r0 is None:
        sys.exit("cannot read the memory of both computes: not started")
    if m0 - r0 < GO_MIB:
        sys.exit(f"no-go: {dest} would keep {m0 - r0} MiB, below {GO_MIB}: not started")
    print(f"go: {dest} would keep about {m0 - r0} MiB; abort by hand, in another bastion shell:\n"
          f"  O --os-compute-api-version 2.80 server migration list --server {server_id}\n"
          f"  O --os-compute-api-version 2.80 server migration abort {server_id} <Id>", flush=True)

    t0 = time.time()

    def log(msg):
        print(f"{time.strftime('%H:%M:%S', time.gmtime())} +{time.time() - t0:5.1f} s  {msg}", flush=True)

    c.compute.live_migrate_server(server_id, host=dest, block_migration="auto")
    log(f"live migration requested, limit {max_s} s")
    low, blind, aborts, reason = m0, 0, 0, None
    while time.time() - t0 < 900:
        time.sleep(1)
        try:
            srv = c.compute.get_server(server_id)
            migs = list(c.compute.server_migrations(server_id))
        except Exception as e:  # an API error must not end the watch
            log(f"API error, watching on: {e}")
            continue
        m = mem(ip)
        if m is None:
            blind += 1
        else:
            blind, low = 0, min(low, m)
        if migs:
            g = migs[0]
            log(f"{g.status}: memory {pct(g.memory_total_bytes, g.memory_remaining_bytes)}, "
                f"disk {pct(g.disk_total_bytes, g.disk_remaining_bytes)} | {dest} MemAvailable {m} MiB")
            if m is not None and m < MIN_MIB:
                reason = reason or f"MemAvailable {m} MiB"
            elif blind >= MAX_BLIND:
                reason = reason or f"memory unread {blind} times"
            elif time.time() - t0 > max_s:
                reason = reason or f"longer than {max_s} s"
            if reason and aborts < 2:
                aborts += 1
                log(f"ABORT ({reason}), attempt {aborts}")
                try:
                    c.compute.abort_server_migration(g, server_id)
                except Exception as e:
                    log(f"abort failed: {e}; by hand: O --os-compute-api-version 2.80 "
                        f"server migration abort {server_id} {g.id}")
        else:
            log(f"task_state {srv.task_state}, host {srv.compute_host} | {dest} MemAvailable {m} MiB")
            if srv.task_state is None:
                break
    else:
        log("still running after 15 minutes: check by hand")

    srv = c.compute.get_server(server_id)
    last = max(c.compute.migrations(server_id=server_id), key=lambda x: x.created_at)
    print(f"after: {srv.status} on {srv.compute_host}, task_state {srv.task_state}; migration {last.id} "
          f"{last.migration_type} {last.status}, {last.source_compute} -> {last.dest_compute}; lowest {dest} "
          f"MemAvailable {low} MiB" + (f"; ABORTED: {reason}" if reason else ""), flush=True)


if __name__ == "__main__":
    main()
