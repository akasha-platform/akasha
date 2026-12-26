"""State of the K3s cluster's VMs, and their SSH host keys (ADR-0074, runbook opentofu-l3.md).

Run from the laptop, with the application credential of `tofu-l3` in the environment
(OS_APPLICATION_CREDENTIAL_ID, OS_APPLICATION_CREDENTIAL_SECRET):

    uv run --isolated --locked --only-group openstack python infra/scripts/k3s_vms.py
    uv run --isolated --locked --only-group openstack python infra/scripts/k3s_vms.py --known-hosts
    uv run --isolated --locked --only-group openstack python infra/scripts/k3s_vms.py --known-hosts k3s-server-1

Without an option it prints each VM and fails if one is not as ADR-0074 wants it. --known-hosts
prints the lines for ~/.ssh/known_hosts: cloud-init writes the host keys on the console at the
first boot, and Nova hands the console over TLS, so no key is accepted on trust. Names after it
limit it to those VMs, so a VM whose console no longer holds its key does not stop the others.
It reads only.
"""

import os
import re
import sys
from pathlib import Path

NAMES = ("k3s-server-1", "k3s-worker-1", "k3s-worker-2")
KEYS = re.compile(
    r"-----BEGIN SSH HOST KEY KEYS-----(.*?)-----END SSH HOST KEY KEYS-----", re.S
)
ED25519 = re.compile(r"^(ssh-ed25519 [A-Za-z0-9+/=]+)", re.M)


def addresses(server):
    """The VM's floating addresses first, then its fixed one."""
    found = [a for network in server.addresses.values() for a in network]
    found.sort(key=lambda a: a["OS-EXT-IPS:type"] != "floating")
    return [a["addr"] for a in found]


def host_key(console):
    """The last ed25519 host key cloud-init printed: the console keeps earlier boots."""
    blocks = KEYS.findall(console.replace("\r", ""))
    keys = ED25519.findall(blocks[-1]) if blocks else []
    return keys[0] if keys else None


def problems(servers):
    wrong = [f"{name}: not found" for name in NAMES if name not in servers]
    for name, server in servers.items():
        if server.status != "ACTIVE":
            wrong.append(f"{name}: {server.status}")
        # Nova gives no image for a VM that boots from a volume. Other volumes are the pods' (ADR-0076).
        if not server.image:
            wrong.append(f"{name}: its root disk is a volume")
        if server.has_config_drive:
            wrong.append(f"{name}: has a config drive")
    workers = [servers[n].host_id for n in NAMES if n in servers and "worker" in n]
    if len(set(workers)) != len(workers):
        wrong.append("the workers are on the same compute")
    return wrong


def main(argv):
    if argv[:1] not in ([], ["--known-hosts"]) or not set(argv[1:]) <= set(NAMES):
        sys.exit("usage: k3s_vms.py [--known-hosts [VM ...]]")
    wanted = argv[1:] or NAMES
    import openstack

    cloud = openstack.connect(
        load_yaml_config=False,
        load_envvars=False,
        auth_type="v3applicationcredential",
        auth={
            "auth_url": "https://api.akasha.internal:5000/v3",
            "application_credential_id": os.environ["OS_APPLICATION_CREDENTIAL_ID"],
            "application_credential_secret": os.environ["OS_APPLICATION_CREDENTIAL_SECRET"],
        },
        region_name="RegionOne",
        interface="public",
        cacert=str(Path(__file__).parents[1] / "pki/akasha-root-ca.crt"),
    )
    servers = {s.name: s for s in cloud.compute.servers() if s.name in NAMES}

    if argv:
        for name in wanted:
            if name not in servers:
                sys.exit(f"{name}: not found")
            console = cloud.compute.get_server_console_output(servers[name])["output"]
            key = host_key(console)
            if key is None:
                sys.exit(f"{name}: no host key on the console (first boot not finished?)")
            for address in addresses(servers[name]):
                print(address, key)
        return

    for name, server in sorted(servers.items()):
        # host_id is the compute's name hashed for the project: equal means the same compute.
        print(name, server.status, f"compute={server.host_id[:8]}", *addresses(server))
    wrong = problems(servers)
    sys.exit("\n".join(f"WRONG {w}" for w in wrong) if wrong else None)


if __name__ == "__main__":
    main(sys.argv[1:])
