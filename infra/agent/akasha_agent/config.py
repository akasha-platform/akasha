"""The agent's configuration: one JSON file written by Ansible (role runner_agent)."""

import json
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

JOB_CREDENTIALS_SECONDS = 900  # the tofu-pr token role's maximum and the pull-request AWS session
APPLY_CREDENTIALS_SECONDS = 3600  # tofu-main's maximum, the main AWS session's, a Keystone token's


@dataclass(frozen=True)
class Stack:
    name: str  # short name in the check run's name: "tofu-plan · l2"
    path: str  # the stack's directory in the repository
    backend: str  # the CI's partial backend configuration on the runner (root-only)

    @property
    def check_name(self):
        return f"tofu-plan · {self.name}"

    @property
    def apply_name(self):
        return f"tofu-apply · {self.name}"


@dataclass(frozen=True)
class Config:
    github_api: str
    app_id: int
    installation_id: int
    repository: str  # owner/name
    owner_id: int  # the owner's numeric GitHub ID: their pull requests plan by themselves
    renovate_id: int  # Renovate's: its pull requests plan after the owner's `/plan <sha>`
    stacks: tuple
    openbao_address: str
    approle_dir: str
    github_key: str  # the Transit key holding the App's private key
    openstack_credential: str  # KV v2 data path of tofu-l2's application credential
    keystone_url: str
    aws_config: str  # role runner_aws's config.json
    aws_dir: str  # its key and certificate (current/)
    tofu: str
    tofu_cli_config: str
    mirror: str
    work_dir: str
    plans_dir: str
    sandbox_allow: tuple  # addresses a job may reach besides S3's ranges
    sandbox_hidden: tuple  # root-only paths the job's unit may not even see
    s3_region: str
    memory_max: str
    runtime_max_sec: int
    apply_runtime_max_sec: int  # an apply of main's plan (ADR-0072: 45 minutes)
    heartbeat_url_file: str
    poll_seconds: int
    drift_url_file: str  # the healthchecks.io check akasha-l2-drift (ADR-0072)
    drift_time: str  # "HH:MM", local time of the nightly drift plan
    drift_timezone: str  # its IANA time zone, from the system's tzdata

    @property
    def zone(self):
        return ZoneInfo(self.drift_timezone)

    @property
    def repository_name(self):
        return self.repository.split("/", 1)[1]

    @property
    def main_dir(self):
        """main's latest plan file per stack, root-only and hidden from the jobs with plans_dir."""
        return f"{self.plans_dir}/main"


def load(path):
    with open(path, encoding="utf-8") as file:
        raw = json.load(file)
    raw["stacks"] = tuple(Stack(**stack) for stack in raw["stacks"])
    raw["sandbox_allow"] = tuple(raw["sandbox_allow"])
    raw["sandbox_hidden"] = tuple(raw["sandbox_hidden"])
    cfg = Config(**raw)
    # The job's state token and AWS session last 900 s from before the job starts: the job must
    # end well within them (tofu show decrypts the plan at the very end).
    if not 0 < cfg.runtime_max_sec <= JOB_CREDENTIALS_SECONDS - 120:
        raise ValueError(f"runtime_max_sec must be at most {JOB_CREDENTIALS_SECONDS - 120}")
    # An apply's credentials are issued just before it and last an hour: init, a graceful stop
    # (job.STOP_SECONDS) and the end of the apply (the state written, encrypted) must fit too.
    if not 0 < cfg.apply_runtime_max_sec <= APPLY_CREDENTIALS_SECONDS - 600:
        raise ValueError(f"apply_runtime_max_sec must be at most {APPLY_CREDENTIALS_SECONDS - 600}")
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", cfg.drift_time):
        raise ValueError("drift_time must be HH:MM")
    cfg.zone  # an unknown time zone fails the start, not the night (ZoneInfoNotFoundError)
    return cfg
