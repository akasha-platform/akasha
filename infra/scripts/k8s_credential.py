"""Create the application credential of a service user of the project `k8s` (ADR-0066).

Runs on the bastion, as `akasha`, with the admin's clouds.yaml of the Kolla session, fed on
stdin from the laptop, once per user (runbook opentofu-l3.md):

    OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal \
      uv run --locked --group openstack python -P - tofu-l3 < infra/scripts/k8s_credential.py

The users exist already, without a password (stack l2-openstack-resources). Keystone lets only a
user create its own credential, so the admin sets a random password, this script logs in with it
and creates the credential. The password is kept nowhere; a next run sets another one.

The credential holds the user's roles on `k8s`, nothing on another project, and cannot create
other credentials (`unrestricted=False`).

stdout carries one line of JSON, {"id": ..., "secret": ...}, and nothing else: the laptop pipes
it into `bao kv put`. Progress and errors go to stderr, without any secret. It refuses to run
when the credential exists, and deletes the one it created if a later step fails.
"""

import json
import resource
import secrets
import sys

import openstack

USERS = {
    "tofu-l3": "OpenTofu, the L3 stack: the cluster's VMs (ADR-0074)",
    "k3s-cloud": "The cluster's cloud provider and Cinder CSI driver (ADR-0010)",
}
DOMAIN = "akasha"
PROJECT = "k8s"


def say(message: str) -> None:
    print(message, file=sys.stderr)


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in USERS:
        say(f"usage: k8s_credential.py {{{'|'.join(USERS)}}}")
        return 2
    name = argv[0]
    # No core dump: the process holds the admin's password and the user's.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    admin = openstack.connect()  # OS_CLOUD and OS_CLIENT_CONFIG_FILE from the environment
    domain = admin.identity.find_domain(DOMAIN, ignore_missing=False)
    project = admin.identity.find_project(PROJECT, ignore_missing=False, domain_id=domain.id)
    user = admin.identity.find_user(name, ignore_missing=False, domain_id=domain.id)
    if any(item.name == name for item in admin.identity.application_credentials(user.id)):
        say(f"STOP: {name} has its application credential; delete it first to create a new one")
        return 1

    password = secrets.token_urlsafe(32)
    admin.identity.update_user(user.id, password=password)
    say(f"set a random password for {name}, kept nowhere")

    # Log in as the user, through the same endpoint, CA, region and interface as the admin.
    # Neither clouds.yaml nor the environment is read: otherwise OS_CLOUD's auth (the admin's)
    # would win over these arguments.
    me = openstack.connect(
        load_yaml_config=False,
        load_envvars=False,
        auth_url=admin.config.get_auth_args()["auth_url"],
        username=name,
        password=password,
        user_domain_id=domain.id,
        project_id=project.id,
        cacert=admin.config.config.get("cacert"),
        region_name=admin.config.get_region_name(),
        interface=admin.config.get_interface(),
    )
    if me.current_user_id != user.id or me.current_project_id != project.id:
        say(f"ERROR: not logged in as {name} on {PROJECT}")
        return 1
    credential = me.identity.create_application_credential(
        user=user.id, name=name, description=USERS[name], unrestricted=False
    )
    try:
        roles = sorted(role["name"] for role in credential.roles)
        say(f"created application credential {name} on {PROJECT}, roles {', '.join(roles)}, without expiry")
        print(json.dumps({"id": credential.id, "secret": credential.secret}), flush=True)
    except BaseException as error:  # undo, so that a new run starts clean (Ctrl-C included)
        say(f"ERROR: {type(error).__name__}; deleting the application credential {name}")
        admin.identity.delete_application_credential(user.id, credential.id)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
