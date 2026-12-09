"""One plan of one stack for one commit, in a transient systemd unit (ADR-0071).

The agent (root) prepares everything outside the sandbox: the commit's files, the provider
mirror, the job's credentials. The job runs `tofu` as a dynamic user with no write access but to
its private /tmp and its state directory, reaches only the addresses it is allowed, and gets its
secrets through systemd's credentials (LoadCredential), never through its unit's environment.
"""

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass

LOCK_PROVIDER = re.compile(r'provider "registry\.opentofu\.org/([^/"]+)/([^"]+)" \{\s*\n\s*version\s*=\s*"([^"]+)"')
SECRETS = ("BAO_TOKEN", "OS_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")

# The job itself: fixed text, never built from the pull request. Its exit status: 0 planned,
# 1 failed. plan.exit holds tofu's -detailed-exitcode (0 no change, 2 changes, 1 error).
SCRIPT = r"""set -eu
for name in BAO_TOKEN OS_TOKEN AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN; do
  export "$name=$(cat "$CREDENTIALS_DIRECTORY/$name")"
done
out="$STATE_DIRECTORY"
tofu init -input=false -no-color -lockfile=readonly -backend-config="$BACKEND" > "$out/init.log" 2>&1 || { echo init > "$out/failed"; exit 1; }
set +e
tofu plan -input=false -no-color -lock=false -detailed-exitcode -out=/tmp/plan > "$out/plan.log" 2>&1
echo $? > "$out/plan.exit"
set -e
[ "$(cat "$out/plan.exit")" != 1 ] || { echo plan > "$out/failed"; exit 1; }
tofu show -no-color /tmp/plan > "$out/plan.txt" 2>&1
tofu show -json /tmp/plan > "$out/plan.json" 2> "$out/show.log"
"""


class JobError(Exception):
    pass


@dataclass(frozen=True)
class Sandbox:
    tofu: str
    cli_config: str
    bao_addr: str
    aws_region: str
    allow: tuple  # CIDRs the job may reach
    memory_max: str
    runtime_max_sec: int


def extract(archive, destination):
    """Unpack GitHub's tarball of one commit into `destination` and return the repository's
    root inside it. Absolute paths, `..`, links leaving the tree, devices and the like are
    refused (tarfile's "data" filter)."""
    with tarfile.open(fileobj=archive, mode="r:gz") as tar:
        members = tar.getmembers()
        roots = {member.name.split("/", 1)[0] for member in members}
        if len(roots) != 1:
            raise JobError("the tarball does not hold a single top directory")
        top = next(iter(roots))
        for member in members:
            parts = member.name.split("/")
            if member.name.startswith("/") or ".." in parts or parts[0] != top:
                raise JobError(f"refused path in the tarball: {member.name[:100]}")
        tar.extractall(destination, filter="data")
    root = os.path.join(destination, top)
    readable(root)
    return root


def locked_packages(lock_text, mirror):
    """The mirror's file for each provider the lock file selects (packed layout of
    `tofu providers mirror`)."""
    return [
        f"{mirror}/registry.opentofu.org/{namespace}/{kind}/terraform-provider-{kind}_{version}_linux_amd64.zip"
        for namespace, kind, version in LOCK_PROVIDER.findall(lock_text)
    ]


def fill_mirror(tofu, stack_dir, mirror):
    """Add the pull request's locked provider versions the mirror lacks. Only versions.tf and
    the lock file are copied: OpenTofu checks the registry's checksums and signature before a
    package becomes visible (ADR-0071 Updates). Returns the packages added."""
    lock_path = os.path.join(stack_dir, ".terraform.lock.hcl")
    with open(lock_path, encoding="utf-8") as file:
        missing = [path for path in locked_packages(file.read(), mirror) if not os.path.exists(path)]
    if not missing:
        return []
    with tempfile.TemporaryDirectory() as work:
        for name in ("versions.tf", ".terraform.lock.hcl"):
            shutil.copyfile(os.path.join(stack_dir, name), os.path.join(work, name))
        result = subprocess.run([tofu, "providers", "mirror", "-platform=linux_amd64", mirror],
                                cwd=work, env={"HOME": "/root", "PATH": "/usr/bin:/bin"},
                                capture_output=True, text=True, timeout=600, check=False)
    if result.returncode != 0:
        raise JobError("the pull request's providers could not be mirrored")
    readable(mirror)
    return [os.path.basename(path) for path in missing]


def readable(tree):
    """Directories 0755 and files 0644 under `tree`, so that a job's dynamic user reads them."""
    for directory, _, files in os.walk(tree):
        os.chmod(directory, 0o755)
        for name in files:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                os.chmod(path, 0o644)


def command(unit, sandbox, stack_dir, backend_file, credentials_dir):
    """The systemd-run command line of a job (no secret in it)."""
    properties = [
        "DynamicUser=yes", "PrivateTmp=yes", "ProtectSystem=strict", "ProtectHome=yes",
        "PrivateDevices=yes", "ProtectProc=invisible", "ProcSubset=pid", "NoNewPrivileges=yes",
        "CapabilityBoundingSet=", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
        "ProtectKernelLogs=yes", "ProtectControlGroups=yes", "LockPersonality=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", "RestrictNamespaces=yes",
        "SystemCallArchitectures=native", "SystemCallFilter=@system-service",
        f"MemoryMax={sandbox.memory_max}", "MemorySwapMax=0", f"RuntimeMaxSec={sandbox.runtime_max_sec}",
        "IPAddressDeny=any", f"IPAddressAllow={' '.join(sandbox.allow)}",
        f"StateDirectory=akasha-job/{unit}", f"WorkingDirectory={stack_dir}",
    ]
    properties += [f"LoadCredential={name}:{credentials_dir}/{name}" for name in SECRETS]
    environment = {
        "HOME": "/tmp", "TF_DATA_DIR": "/tmp/tofu", "TF_IN_AUTOMATION": "1",
        "TF_CLI_CONFIG_FILE": sandbox.cli_config, "BAO_ADDR": sandbox.bao_addr,
        "AWS_REGION": sandbox.aws_region, "BACKEND": backend_file,
        "PATH": f"{os.path.dirname(sandbox.tofu)}:/usr/bin:/bin",
    }
    argv = ["systemd-run", "--wait", "--collect", "--quiet", f"--unit={unit}"]
    argv += [f"--property={item}" for item in properties]
    argv += [f"--setenv={key}={value}" for key, value in environment.items()]
    argv += ["/bin/sh", "-c", SCRIPT]
    return argv


def write_credentials(directory, secrets):
    """Root-only files that systemd copies into the job's credentials directory."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    for name in SECRETS:
        path = os.path.join(directory, name)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as file:
            file.write(secrets[name])


def summarize(plan):
    """(title, summary) of `tofu show -json`: counts and resource addresses only, since the
    repository is public; the full plan stays on the runner."""
    symbols = {("create",): "+", ("update",): "~", ("delete",): "-",
               ("delete", "create"): "-/+", ("create", "delete"): "+/-"}
    add = change = destroy = 0
    lines = []
    for resource in plan.get("resource_changes", []):
        actions = tuple(resource.get("change", {}).get("actions", []))
        symbol = symbols.get(actions)
        if symbol is None:
            continue  # no-op, read
        add += "create" in actions
        change += actions == ("update",)
        destroy += "delete" in actions
        lines.append(f"{symbol} {resource.get('address', '?')}")
    title = f"Plan: {add} to add, {change} to change, {destroy} to destroy." if lines else "No changes."
    summary = title + ("\n\n```\n" + "\n".join(lines[:200]) + ("\n…" if len(lines) > 200 else "") + "\n```" if lines else "")
    return title, summary


def read_outputs(state_dir):
    """What the job left: (failed step or None, plan JSON or None)."""
    failed_path = os.path.join(state_dir, "failed")
    if os.path.exists(failed_path):
        with open(failed_path, encoding="ascii") as file:
            return file.read().strip() or "unknown", None
    json_path = os.path.join(state_dir, "plan.json")
    if not os.path.exists(json_path):
        return "no output", None
    with open(json_path, encoding="utf-8") as file:
        return None, json.load(file)
