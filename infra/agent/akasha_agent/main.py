"""The agent's loop (ADR-0071): poll the pull requests, plan what is due one job at a time,
report each plan as a check run, ping healthchecks.io after each cycle."""

import io
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

from . import aws, config, github, job, keystone, openbao, policy, web

STALE_AFTER = 1800  # seconds: an "in progress" check run older than this was left by a crash
ID = "akasha-ci-agent"


def log(message):
    print(message, flush=True)  # the journal of akasha-agent.service


class Agent:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bao = openbao.OpenBao(cfg.openbao_address, cfg.approle_dir)
        self.gh = github.GitHub(cfg.github_api, cfg.app_id, cfg.installation_id, cfg.repository,
                                lambda data: self.bao.sign(cfg.github_key, data))
        self.done = set()  # (sha, stack name) completed during this run
        self.s3 = (0.0, ())  # (fetched at, ranges)

    # --- One cycle -------------------------------------------------------------------------

    def cycle(self):
        for pull in sorted(self.gh.open_pulls(), key=lambda item: item.get("number", 0)):
            sha = (pull.get("head") or {}).get("sha", "")
            due = [stack for stack in self.cfg.stacks if (sha, stack.name) not in self.done]
            if not due:
                continue
            files = self.gh.pull_files(pull["number"])
            comments = None
            for stack in due:
                if not policy.touches(files, stack.path):
                    self.done.add((sha, stack.name))
                    continue
                if comments is None:
                    comments = self.gh.comments(pull["number"])
                allowed, reason = policy.decide(pull, files, comments, stack.path,
                                                self.cfg.owner_id, self.cfg.renovate_id)
                if not allowed:
                    log(f"#{pull['number']} {sha[:12]} {stack.name}: skipped, {reason}")
                    if reason != policy.WAITING:  # a /plan may come later for this commit
                        self.done.add((sha, stack.name))
                    continue
                if self.already_planned(sha, stack):
                    self.done.add((sha, stack.name))
                    continue
                log(f"#{pull['number']} {sha[:12]} {stack.name}: planning ({reason})")
                self.plan(pull["number"], sha, stack)
                self.done.add((sha, stack.name))

    def already_planned(self, sha, stack):
        """True when a check run of the App exists for this commit and stack; one left "in
        progress" by a crash is closed as timed out, and the commit is planned again."""
        for run in self.gh.check_runs(sha, stack.check_name):
            if run.get("status") == "completed":
                return True
            started = datetime.fromisoformat(run["started_at"].replace("Z", "+00:00"))
            if (datetime.now(timezone.utc) - started).total_seconds() < STALE_AFTER:
                return True
            self.gh.complete_check(run["id"], "timed_out", "Interrupted", "The agent stopped during this plan.")
        return False

    # --- One job ---------------------------------------------------------------------------

    def s3_ranges(self):
        fetched, ranges = self.s3
        if time.time() - fetched > 86400 or not ranges:
            self.s3 = (time.time(), tuple(aws.s3_ranges(self.cfg.s3_region)))
        return self.s3[1]

    def plan(self, number, sha, stack):
        cfg = self.cfg
        unit = f"akasha-job-{stack.name}-{number}-{sha[:12]}"
        work = os.path.join(cfg.work_dir, unit)
        secrets_dir = os.path.join("/run/akasha-agent", unit)
        state_dir = os.path.join("/var/lib/private/akasha-job", unit)
        check_id = self.gh.create_check(sha, stack.check_name, "Planning", f"{ID} is planning {stack.path}.")
        os_token = None
        try:
            os.makedirs(work)
            os.chmod(work, 0o755)  # the agent's umask is 077; the job's dynamic user reads this tree
            root = job.extract(io.BytesIO(self.gh.tarball(sha)), work)
            stack_dir = os.path.join(root, stack.path)
            if not os.path.isdir(stack_dir):
                raise job.JobError(f"{stack.path} is not in the commit")
            added = job.fill_mirror(cfg.tofu, stack_dir, cfg.mirror)
            if added:
                log(f"mirrored {', '.join(added)}")
            backend = os.path.join(work, "backend.tfbackend")
            shutil.copyfile(stack.backend, backend)
            os.chmod(backend, 0o644)

            state_token, _ = self.bao.child_token("tofu-pr")
            main_token, _ = self.bao.child_token("tofu-main")
            credential = self.bao.read_kv(cfg.openstack_credential, main_token)
            os_token = keystone.issue_token(cfg.keystone_url, credential["id"], credential["secret"])
            del credential, main_token
            session = aws.session(cfg.aws_config, cfg.aws_dir, "pr", 900)
            job.write_credentials(secrets_dir, {
                "BAO_TOKEN": state_token, "OS_TOKEN": os_token,
                "AWS_ACCESS_KEY_ID": session["AccessKeyId"], "AWS_SECRET_ACCESS_KEY": session["SecretAccessKey"],
                "AWS_SESSION_TOKEN": session["SessionToken"]})

            sandbox = job.Sandbox(cfg.tofu, cfg.tofu_cli_config, cfg.openbao_address, cfg.s3_region,
                                  cfg.sandbox_allow + self.s3_ranges(), cfg.memory_max, cfg.runtime_max_sec)
            subprocess.run(job.command(unit, sandbox, stack_dir, backend, secrets_dir),
                           timeout=cfg.runtime_max_sec + 60, check=False)
            failed, plan = job.read_outputs(state_dir)
            kept = self.keep(state_dir, number, sha, stack)
            if failed:
                self.gh.complete_check(check_id, "failure", f"tofu {failed} failed",
                                       f"`tofu {failed}` failed. The log is on the runner: `{kept}`.")
                log(f"#{number} {sha[:12]} {stack.name}: {failed} failed")
            else:
                title, summary = job.summarize(plan)
                self.gh.complete_check(check_id, "success", title, summary + f"\n\nFull plan on the runner: `{kept}`.")
                log(f"#{number} {sha[:12]} {stack.name}: {title}")
        except Exception as error:  # the check run must not stay "in progress"
            self.gh.complete_check(check_id, "failure", "Agent error", f"{type(error).__name__}: {error}")
            log(f"#{number} {sha[:12]} {stack.name}: agent error {type(error).__name__}: {error}")
        finally:
            if os_token:
                try:
                    keystone.revoke_token(cfg.keystone_url, os_token)
                except Exception as error:
                    log(f"revoking the job's Keystone token failed: {error}")
            shutil.rmtree(secrets_dir, ignore_errors=True)
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(state_dir, ignore_errors=True)

    def keep(self, state_dir, number, sha, stack):
        """Copy the job's outputs to the root-only plans directory; return where."""
        target = os.path.join(self.cfg.plans_dir, f"{number}-{sha[:12]}-{stack.name}")
        if os.path.isdir(state_dir):
            shutil.copytree(state_dir, target, dirs_exist_ok=True)
        return target

    # --- Heartbeat ---------------------------------------------------------------------------

    def ping(self, failure=None):
        try:
            with open(self.cfg.heartbeat_url_file, encoding="ascii") as file:
                url = file.read().strip()
            web.request("POST", url + ("/fail" if failure else ""), body=(failure or "ok").encode()[:1000])
        except Exception as error:  # never let the heartbeat stop the agent
            log(f"heartbeat failed: {type(error).__name__}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cfg = config.load(argv[0] if argv else "/etc/akasha/runner-agent/agent.json")
    os.umask(0o077)
    agent = Agent(cfg)
    log(f"{ID} started: {cfg.repository}, stacks {', '.join(stack.name for stack in cfg.stacks)}")
    while True:
        try:
            agent.cycle()
            agent.ping()
        except Exception as error:
            log(f"cycle failed: {type(error).__name__}: {error}")
            agent.ping(f"{type(error).__name__}: {error}")
        time.sleep(cfg.poll_seconds)
