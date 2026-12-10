"""One plan or apply of one stack for one commit, in a transient systemd unit (ADR-0071,
ADR-0072).

The agent (root) prepares everything outside the sandbox: the commit's files, the provider
mirror, the job's credentials. The job runs `tofu` as a dynamic user with no write access but to
its private /tmp and its state directory, reaches only the addresses it is allowed, and gets its
secrets through systemd's credentials (LoadCredential), never through its unit's environment.

The job runs the pull request's code: everything it leaves is untrusted. The agent reads its
outputs without following links, only regular files, and only up to a size.
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass

# A lock file's provider block, in the only form `tofu` writes. Anything else that says
# "provider" (another spelling, an indented or commented block) makes the lock file refused.
LOCK_PROVIDER = re.compile(
    r'^provider "registry\.opentofu\.org/([a-z0-9-]+)/([a-z0-9-]+)" \{\n  version     = "([0-9A-Za-z.+-]+)"\n',
    re.MULTILINE)
SECRETS = ("BAO_TOKEN", "OS_TOKEN", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
BACKEND = "backend"  # a credential too: it names the private bucket
FAILED_STEPS = ("init", "plan", "apply")
MAX_JSON = 10 * 1024 * 1024  # the runner has 512 MiB; L2's plan JSON is far smaller
MAX_SMALL = 64
MAX_TREE = 200 * 1024 * 1024  # the commit's files, unpacked
MAX_MEMBERS = 20000
KEPT = ("failed", "init.log", "plan.log", "plan.exit", "plan.txt", "show.log", "apply.log")  # not plan.json
PLAN_FILE = "plan.tfplan"  # a plan of main, encrypted by OpenTofu (ADR-0068), left in the state directory
APPLY_PLAN = ".akasha-main.tfplan"  # the same file, copied into the commit's stack for the apply
# "Apply complete! Resources: 0 added, 1 changed, 0 destroyed[, 1 forgotten]." (tofu's own line)
APPLIED = re.compile(r"^Apply complete! Resources: ([0-9a-z, ]{1,120})\.$", re.MULTILINE)

# The jobs themselves: fixed text, never built from the pull request. plan.exit holds tofu's
# -detailed-exitcode (0 no change, 2 changes, 1 error); `failed` names the step that failed.
_START = r"""set -eu
for name in BAO_TOKEN OS_TOKEN AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN; do
  export "$name=$(cat "$CREDENTIALS_DIRECTORY/$name")"
done
out="$STATE_DIRECTORY"
tofu init -input=false -no-color -lockfile=readonly -backend-config="$CREDENTIALS_DIRECTORY/backend" > "$out/init.log" 2>&1 || { echo init > "$out/failed"; exit 1; }
"""
_PLAN = r"""set +e
tofu plan -input=false -no-color {lock} -detailed-exitcode -out={plan} > "$out/plan.log" 2>&1
echo $? > "$out/plan.exit"
set -e
[ "$(cat "$out/plan.exit")" != 1 ] || {{ echo plan > "$out/failed"; exit 1; }}
tofu show -no-color {plan} > "$out/plan.txt" 2>&1
tofu show -json {plan} > "$out/plan.json" 2> "$out/show.log"
"""
# A pull request's plan: no lock, the plan file stays in the job's private /tmp.
SCRIPT = _START + _PLAN.format(lock="-lock=false", plan="/tmp/plan")
# main's plan: the state locked, the plan file kept for /apply (ADR-0072).
MAIN_SCRIPT = _START + _PLAN.format(lock="-lock-timeout=2m", plan=f'"$out/{PLAN_FILE}"')
# The apply of that plan file, which OpenTofu refuses when stale.
APPLY_SCRIPT = _START + f"""tofu apply -input=false -no-color -lock-timeout=5m {APPLY_PLAN} > "$out/apply.log" 2>&1 || {{ echo apply > "$out/failed"; exit 1; }}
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
    hidden: tuple  # root-only paths the job may not even see


# --- The commit's files ------------------------------------------------------------------------


def extract(archive, destination):
    """Unpack GitHub's tarball of one commit into `destination` and return the repository's
    root inside it. Everything must lie under one top directory without `..` or an absolute
    path; tarfile's "data" filter also refuses links leaving the tree, devices and the like."""
    with tarfile.open(fileobj=archive, mode="r:gz") as tar:
        members = []
        for member in tar:
            members.append(member)
            if len(members) > MAX_MEMBERS:
                raise JobError(f"more than {MAX_MEMBERS} files in the tarball")
        if sum(member.size for member in members) > MAX_TREE:
            raise JobError("the tarball's files are too large")
        roots = {member.name.split("/", 1)[0] for member in members}
        if len(roots) != 1:
            raise JobError("the tarball does not hold a single top directory")
        top = next(iter(roots))
        for member in members:
            parts = member.name.split("/")
            if member.name.startswith("/") or ".." in parts or parts[0] != top:
                raise JobError(f"refused path in the tarball: {member.name[:100]!r}")
        tar.extractall(destination, filter="data")
    root = os.path.join(destination, top)
    readable(root)
    return root


def readable(tree):
    """Directories 0755 and files 0644 under `tree`, so that a job's dynamic user reads them."""
    for directory, _, files in os.walk(tree):
        os.chmod(directory, 0o755)
        for name in files:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                os.chmod(path, 0o644)


# --- The provider mirror -----------------------------------------------------------------------


def locked_packages(lock_text, mirror):
    """The mirror's file for each provider the lock file selects (packed layout of
    `tofu providers mirror`)."""
    return [
        f"{mirror}/registry.opentofu.org/{namespace}/{kind}/terraform-provider-{kind}_{version}_linux_amd64.zip"
        for namespace, kind, version in LOCK_PROVIDER.findall(lock_text)
    ]


def locked_providers(lock_text):
    """The providers of a lock file (registry.opentofu.org/ns/type), or JobError when a block
    is not in the form `tofu` writes: the lock file is the pull request's, hence hostile."""
    found = LOCK_PROVIDER.findall(lock_text)
    if "provider" in LOCK_PROVIDER.sub("", lock_text):  # fail closed, even on a comment
        raise JobError("the lock file holds a provider block not written by tofu")
    return {f"registry.opentofu.org/{namespace}/{kind}" for namespace, kind, _ in found}


def mirrored_providers(mirror):
    """The providers the mirror holds (from main's lock files): registry.opentofu.org/ns/type."""
    base = os.path.join(mirror, "registry.opentofu.org")
    if not os.path.isdir(base):
        return set()
    return {f"registry.opentofu.org/{namespace}/{kind}"
            for namespace in os.listdir(base) for kind in os.listdir(os.path.join(base, namespace))}


def refused_providers(lock_text, allowed):
    """Providers of the lock file that are not already in the mirror: a pull request may change
    a provider's version, never add one, so that the agent (root, outside the sandbox) fetches
    only providers of `main`'s lock files, from registry.opentofu.org only."""
    return sorted(locked_providers(lock_text) - allowed)


def versions_tf(providers):
    """A configuration requiring exactly `providers`: the pull request's versions.tf is not used."""
    lines = ["terraform {", "  required_providers {"]
    for index, address in enumerate(sorted(providers)):
        lines.append(f'    p{index} = {{ source = "{address}" }}')
    return "\n".join(lines + ["  }", "}", ""])


def fill_mirror(tofu, stack_dir, mirror):
    """Add the pull request's locked versions of the mirror's providers when missing. Only
    versions.tf and the lock file are copied; OpenTofu checks the registry's checksums and
    signature before a package becomes visible (ADR-0071 Updates). Returns the packages added."""
    with open(os.path.join(stack_dir, ".terraform.lock.hcl"), encoding="utf-8") as file:
        lock = file.read()
    before = mirrored_providers(mirror)
    refused = refused_providers(lock, before)
    if refused:
        raise JobError(f"providers not allowed: {', '.join(refused)}")
    missing = [path for path in locked_packages(lock, mirror) if not os.path.exists(path)]
    if not missing:
        return []
    with tempfile.TemporaryDirectory() as work:
        with open(os.path.join(work, "versions.tf"), "w", encoding="utf-8") as file:
            file.write(versions_tf(locked_providers(lock)))
        with open(os.path.join(work, ".terraform.lock.hcl"), "w", encoding="utf-8") as file:
            file.write(lock)
        result = subprocess.run([tofu, "providers", "mirror", "-platform=linux_amd64", mirror], cwd=work,
                                env={"HOME": work, "PATH": "/usr/bin:/bin", "TF_CLI_CONFIG_FILE": "/dev/null"},
                                capture_output=True, text=True, timeout=600, check=False)
    if mirrored_providers(mirror) != before:
        raise JobError("the mirror gained a provider")
    if result.returncode != 0:
        raise JobError("the pull request's providers could not be mirrored")
    readable(mirror)
    return [os.path.basename(path) for path in missing]


# --- The sandbox -------------------------------------------------------------------------------


STOP_SECONDS = 300  # an apply stopped (its runtime, the agent's stop) ends its calls and writes the state


def command(unit, sandbox, stack_dir, credentials_dir, script=SCRIPT, graceful=False):
    """The systemd-run command line of a job (no secret in it). A graceful job (an apply) is
    stopped with SIGINT, OpenTofu's interrupt: it finishes the calls under way, writes the state
    and releases the lock (ADR-0072 Updates)."""
    properties = [
        "DynamicUser=yes", "PrivateTmp=yes", "ProtectSystem=strict", "ProtectHome=yes",
        "PrivateDevices=yes", "ProtectProc=invisible", "ProcSubset=pid", "NoNewPrivileges=yes",
        "CapabilityBoundingSet=", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
        "ProtectKernelLogs=yes", "ProtectControlGroups=yes", "LockPersonality=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", "RestrictNamespaces=yes",
        "SystemCallArchitectures=native", "SystemCallFilter=@system-service",
        f"MemoryMax={sandbox.memory_max}", "MemorySwapMax=0", f"RuntimeMaxSec={sandbox.runtime_max_sec}",
        "TasksMax=512", "LimitFSIZE=256M",
        "IPAddressDeny=any", f"IPAddressAllow={' '.join(sandbox.allow)}",
        f"InaccessiblePaths={' '.join('-' + path for path in sandbox.hidden + ('/run/dbus',))}",
        f"StateDirectory=akasha-job/{unit}", f"WorkingDirectory={stack_dir}",
    ]
    if graceful:
        properties += ["KillSignal=SIGINT", f"TimeoutStopSec={STOP_SECONDS}"]
    properties += [f"LoadCredential={name}:{credentials_dir}/{name}" for name in SECRETS + (BACKEND,)]
    environment = {
        "HOME": "/tmp", "TF_DATA_DIR": "/tmp/tofu", "TF_IN_AUTOMATION": "1",
        "TF_CLI_CONFIG_FILE": sandbox.cli_config, "BAO_ADDR": sandbox.bao_addr,
        "AWS_REGION": sandbox.aws_region, "PATH": f"{os.path.dirname(sandbox.tofu)}:/usr/bin:/bin",
        # OS_TOKEN has no scope of its own: gophercloud refuses it while the OpenStack provider
        # may reauthenticate, its default (allow_reauth, from OS_ALLOW_REAUTH).
        "OS_ALLOW_REAUTH": "false",
    }
    argv = ["systemd-run", "--wait", "--collect", "--quiet", f"--unit={unit}"]
    argv += [f"--property={item}" for item in properties]
    argv += [f"--setenv={key}={value}" for key, value in environment.items()]
    argv += ["/bin/sh", "-c", script]
    return argv


def write_credentials(directory, secrets):
    """Root-only files that systemd copies into the job's credentials directory."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    for name in SECRETS + (BACKEND,):
        path = os.path.join(directory, name)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(secrets[name])


# --- The job's outputs (untrusted) ---------------------------------------------------------------


def read_regular(path, limit):
    """The bytes of a regular file the job left, or None. Never follows a link, never blocks on
    a FIFO, refuses devices and files larger than `limit`."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            return None
        return file.read(limit + 1)[:limit]


def read_outputs(state_dir):
    """What the job left: (failed step or None, plan JSON or None, tofu's plan exit code)."""
    failed = read_regular(os.path.join(state_dir, "failed"), MAX_SMALL)
    if failed is not None:
        step = failed.decode("ascii", "replace").strip()
        return (step if step in FAILED_STEPS else "unknown"), None, None
    exit_code = read_regular(os.path.join(state_dir, "plan.exit"), MAX_SMALL)
    raw = read_regular(os.path.join(state_dir, "plan.json"), MAX_JSON)
    if exit_code is None or raw is None:
        return "no output", None, None
    try:
        plan, code = json.loads(raw), int(exit_code.strip())
    except (ValueError, RecursionError):  # RecursionError: JSON nested too deep
        return "unreadable output", None, None
    if not isinstance(plan, dict) or not isinstance(plan.get("resource_changes", []), list):
        return "unreadable output", None, None
    return None, plan, code


def read_applied(state_dir):
    """What an apply left: (failed step or None, title)."""
    failed = read_regular(os.path.join(state_dir, "failed"), MAX_SMALL)
    if failed is not None:
        step = failed.decode("ascii", "replace").strip()
        return (step if step in FAILED_STEPS else "unknown"), None
    log = read_regular(os.path.join(state_dir, "apply.log"), MAX_JSON)
    match = APPLIED.search(log.decode("utf-8", "replace")) if log is not None else None
    if match is None:
        return "no output", None
    return None, f"Applied: {match.group(1)}."


def take_plan(state_dir, target):
    """Move main's plan file (regular, size capped) from the job's state directory into the
    root-only file `target`; returns its SHA-256, or None when the job left no such file."""
    data = read_regular(os.path.join(state_dir, PLAN_FILE), MAX_JSON)
    if data is None:
        return None
    write_private(target, data)
    return sha256(data)


def write_private(path, data, mode=0o600):
    """Write a new file, never through a link nor over an existing file."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    os.fchmod(descriptor, mode)  # the agent's umask (077) would narrow `mode`
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with open(path, "rb") as file:
        return sha256(file.read())


def keep(state_dir, target):
    """Copy the job's known outputs (regular files only, sizes capped) into the root-only
    directory `target`; plan.json, which holds sensitive values in clear, is not kept."""
    os.makedirs(target, mode=0o700, exist_ok=True)
    for name in KEPT:
        data = read_regular(os.path.join(state_dir, name), MAX_JSON)
        if data is None:
            continue
        descriptor = os.open(os.path.join(target, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                             0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)


# --- The check run's text ----------------------------------------------------------------------


def summarize(plan, exit_code):
    """(title, summary) of `tofu show -json`: counts and resource addresses only, since the
    repository is public; the full plan stays on the runner. Every action but no-op and read is
    listed, so that what the owner approves is never shorter than the plan (ADR-0072)."""
    symbols = {"create": "+", "update": "~", "delete": "-", "forget": "!"}
    counts = dict.fromkeys(("import", "create", "update", "delete", "forget"), 0)
    lines = []
    for resource in plan.get("resource_changes", []):
        change_ = resource.get("change") if isinstance(resource, dict) else None
        actions = change_.get("actions") if isinstance(change_, dict) else None
        if not isinstance(actions, list) or not all(isinstance(item, str) for item in actions):
            continue
        importing = isinstance(change_.get("importing"), dict)
        if actions in (["no-op"], ["read"]) and not importing:
            continue
        for action in set(actions) & set(counts):
            counts[action] += 1
        counts["import"] += importing
        symbol = "/".join(symbols.get(action, "?") for action in actions if action != "no-op") or "<="
        address = resource.get("address")
        address = address[:300].replace("`", "'") if isinstance(address, str) else "?"  # keys come from the PR
        lines.append(f"{symbol} {address}" + (" (import)" if importing else ""))
    outputs = plan.get("output_changes")
    outputs_change = isinstance(outputs, dict) and any(
        isinstance(item, dict) and item.get("actions") not in (["no-op"], None) for item in outputs.values())
    if lines:
        title = "Plan: " + (f"{counts['import']} to import, " if counts["import"] else "")
        title += f"{counts['create']} to add, {counts['update']} to change, {counts['delete']} to destroy"
        title += f", {counts['forget']} to forget." if counts["forget"] else "."
    elif exit_code == 2:
        title = "Changes to outputs only."
    else:
        title = "No changes."
    if not lines:
        return title, title
    shown = "\n".join(lines[:200]) + ("\n…" if len(lines) > 200 else "")
    return title, f"{title}\n\n```\n{shown}\n```" + ("\n\nOutputs change too." if outputs_change else "")
