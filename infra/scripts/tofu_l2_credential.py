"""Create the OpenStack user `tofu-l2` and its application credential (ADR-0067).

Runs once, on the bastion, as `akasha`, with the admin's clouds.yaml of the Kolla session
(`akasha-kolla-passwords read`), fed on stdin from the laptop (runbook opentofu-l2.md):

    OS_CLIENT_CONFIG_FILE=/run/akasha-kolla/clouds.yaml OS_CLOUD=kolla-admin-internal \
      uv run --locked --group openstack python -P - < infra/scripts/tofu_l2_credential.py

It creates the user in the Default domain with a random password that never leaves this
process, gives it the role `admin` on the project `admin`, logs in as the user and creates its
application credential (Keystone lets a user create only its own). The password is not kept: a
lost or leaked credential is replaced by deleting the user and running this again.

stdout carries one line of JSON, {"id": ..., "secret": ...}, and nothing else: the laptop pipes
it into `bao kv put kv/openstack/tofu-l2 -`. Progress and errors go to stderr, without any
secret. It refuses to run when the user exists, and deletes the user it created if a later step
fails or is interrupted, so that stdout stays empty and nothing is written to OpenBao.
"""

import json
import resource
import secrets
import sys

import openstack

USER = "tofu-l2"
PROJECT = "admin"
ROLE = "admin"
DESCRIPTION = "OpenTofu, the L2 stack applied from the laptop (ADR-0067)"


def say(message: str) -> None:
    print(message, file=sys.stderr)


def main() -> int:
    # No core dump: the process holds the admin's password and the new user's.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    admin = openstack.connect()  # OS_CLOUD and OS_CLIENT_CONFIG_FILE from the environment
    domain = admin.identity.find_domain("Default", ignore_missing=False)
    if admin.identity.find_user(USER, ignore_missing=True, domain_id=domain.id) is not None:
        say(f"STOP: user {USER} exists; delete it first to create a new credential")
        return 1
    project = admin.identity.find_project(PROJECT, ignore_missing=False, domain_id=domain.id)
    role = admin.identity.find_role(ROLE, ignore_missing=False)

    password = secrets.token_urlsafe(32)
    user_id = admin.identity.create_user(
        name=USER, domain_id=domain.id, password=password, description=DESCRIPTION, is_enabled=True
    ).id
    say(f"created user {USER} ({user_id}) in the Default domain")
    try:
        admin.identity.assign_project_role_to_user(project.id, user_id, role.id)
        # The assignment reports a failure as a return value, not an exception: check it.
        if not admin.identity.validate_user_has_project_role(project.id, user_id, role.id):
            raise RuntimeError(f"role {ROLE} on project {PROJECT} not assigned")
        say(f"assigned role {ROLE} on project {PROJECT}")

        # Log in as the new user, through the same endpoint, CA, region and interface as the
        # admin. Neither clouds.yaml nor the environment is read: otherwise OS_CLOUD's auth
        # (the admin's) would win over these arguments.
        me = openstack.connect(
            load_yaml_config=False,
            load_envvars=False,
            auth_url=admin.config.get_auth_args()["auth_url"],
            username=USER,
            password=password,
            user_domain_id=domain.id,
            project_name=PROJECT,
            project_domain_id=domain.id,
            cacert=admin.config.config.get("cacert"),
            region_name=admin.config.get_region_name(),
            interface=admin.config.get_interface(),
        )
        if me.current_user_id != user_id:
            raise RuntimeError(f"logged in as another user than {USER}")
        credential = me.identity.create_application_credential(
            user=user_id, name=USER, description=DESCRIPTION, unrestricted=False
        )
        say(f"created application credential {USER}, without expiry")
    except BaseException as error:  # undo, so that a new run starts clean (Ctrl-C included)
        say(f"ERROR: {type(error).__name__}: {error}; deleting user {USER}")
        try:
            admin.identity.delete_user(user_id)
        except Exception as undo:
            say(f"ERROR: {type(undo).__name__}: {undo}; delete user {USER} by hand (runbook opentofu-l2.md)")
        return 1

    print(json.dumps({"id": credential.id, "secret": credential.secret}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
