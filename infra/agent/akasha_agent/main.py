"""The agent's loop (ADR-0071, ADR-0072): poll the pull requests, plan what is due one job at a
time, report each plan as a check run (a skipped one when the stack is untouched), ping
healthchecks.io after each cycle and each job."""

import glob
import io
import os
import shutil
import signal
import subprocess
import sys
import time

from . import aws, config, github, job, keystone, openbao, policy, web

ID = "akasha-ci-agent"
AGENT_ERROR = "Agent error"
SKIPPED = "Not changed"
RETRY_AFTER = 600  # seconds before a commit whose plan failed for the agent's own reasons is tried again
KEEP_PLANS = 100
RECHECK_WAITING = 300  # seconds between two reads of a waiting pull request's comments
RUN_DIR = "/run/akasha-agent"
STATE_ROOT = "/var/lib/private/akasha-job"
UNIT_PREFIX = "akasha-job-"


def log(message):
    """One line in the journal of akasha-agent.service; names from a pull request cannot add lines."""
    print("".join(char if char.isprintable() else "?" for char in str(message)), flush=True)


class Agent:
    def __init__(self, cfg):
        self.cfg = cfg
        self.bao = openbao.OpenBao(cfg.openbao_address, cfg.approle_dir)
        self.gh = github.GitHub(cfg.github_api, cfg.app_id, cfg.installation_id, cfg.repository,
                                lambda data: self.bao.sign(cfg.github_key, data))
        self.done = set()  # (sha, stack) settled during this run
        self.retry = {}  # (sha, stack) -> time before which an agent error is not retried
        self.seen = {}  # pull number -> (updated_at, time) of the last look at a waiting pull request
        self.s3 = (0.0, ())

    # --- Start ------------------------------------------------------------------------------

    def clean_start(self):
        """Nothing survives a stop: jobs, their secrets, work and state directories. A check run
        still "in progress" is closed when its commit is looked at (there is only one agent)."""
        subprocess.run(["systemctl", "stop", f"{UNIT_PREFIX}*"], capture_output=True, check=False)
        for pattern in (f"{RUN_DIR}/*", f"{self.cfg.work_dir}/*", f"{STATE_ROOT}/*", "/var/lib/akasha-job/*"):
            for path in glob.glob(pattern):
                if os.path.islink(path) or not os.path.isdir(path):
                    os.unlink(path)
                else:
                    shutil.rmtree(path, ignore_errors=True)

    # --- One cycle --------------------------------------------------------------------------

    def cycle(self):
        pulls = self.gh.open_pulls()
        if len(pulls) >= 100:
            log("100 open pull requests or more: only the first 100 are looked at")
        for pull in sorted(pulls, key=lambda item: item.get("number", 0)):
            try:
                self.look_at(pull)
            except Exception as error:  # one pull request never stops the others
                log(f"#{pull.get('number')}: {type(error).__name__}: {error}")

    def look_at(self, pull):
        number, sha = pull["number"], (pull.get("head") or {}).get("sha", "")
        now = time.time()
        due = [stack for stack in self.cfg.stacks
               if (sha, stack.name) not in self.done and self.retry.get((sha, stack.name), 0) <= now]
        if not due:
            return
        last = self.seen.get(number)
        if last and last[0] == pull.get("updated_at") and now - last[1] < RECHECK_WAITING:
            return  # a waiting pull request, unchanged and looked at a moment ago
        files = self.gh.pull_files(number)
        comments = None
        waiting = False
        for stack in due:
            key = (sha, stack.name)
            if not policy.touches(files, stack.path):
                # The check is required on every pull request (ADR-0072): report it, once.
                if not self.gh.check_runs(sha, stack.check_name):
                    self.gh.skip_check(sha, stack.check_name, SKIPPED,
                                       f"This pull request does not change `{stack.path}`: nothing to plan.")
                self.done.add(key)
                continue
            if comments is None:
                comments = self.gh.comments(number)
            allowed, reason = policy.decide(pull, files, comments, stack.path, self.cfg.owner_id, self.cfg.renovate_id)
            if not allowed:
                if reason == policy.WAITING:
                    waiting = True  # a /plan may come later for this commit
                else:
                    self.done.add(key)
                log(f"#{number} {sha[:12]} {stack.name}: skipped, {reason}")
                continue
            if self.already_planned(sha, stack):
                self.done.add(key)
                continue
            log(f"#{number} {sha[:12]} {stack.name}: planning ({reason})")
            if self.plan(number, sha, stack):
                self.done.add(key)
                self.retry.pop(key, None)
            else:
                self.retry[key] = time.time() + RETRY_AFTER
            self.ping()
        if waiting:
            self.seen[number] = (pull.get("updated_at"), now)
        else:
            self.seen.pop(number, None)

    def already_planned(self, sha, stack):
        """True when the App completed a plan of this commit and stack, other than an agent
        error. A run still "in progress" was left by a stop (one agent, one job at a time): it is
        closed, and the commit is planned again."""
        planned = False
        for run in self.gh.check_runs(sha, stack.check_name):
            if run.get("status") != "completed":
                self.gh.complete_check(run["id"], "failure", "Interrupted", "The agent stopped during this plan.")
            elif (run.get("output") or {}).get("title") not in (AGENT_ERROR, "Interrupted"):
                planned = True
        return planned

    # --- One job ----------------------------------------------------------------------------

    def s3_ranges(self):
        fetched, ranges = self.s3
        if time.time() - fetched > 86400 or not ranges:
            self.s3 = (time.time(), tuple(aws.s3_ranges(self.cfg.s3_region)))
        return self.s3[1]

    def plan(self, number, sha, stack):
        """Plan the commit; True when the result is the plan's (success or tofu's failure),
        False after an agent error (to be retried)."""
        cfg = self.cfg
        unit = f"{UNIT_PREFIX}{stack.name}-{number}-{sha[:12]}-{int(time.time())}"
        work = os.path.join(cfg.work_dir, unit)
        secrets_dir = os.path.join(RUN_DIR, unit)
        state_dir = os.path.join(STATE_ROOT, unit)
        check_id = self.gh.create_check(sha, stack.check_name, "Planning", f"{ID} is planning `{stack.path}`.")
        os_token = None
        try:
            os.makedirs(work)
            os.chmod(work, 0o755)  # the agent's umask is 077; the job's dynamic user reads this tree
            root = job.extract(io.BytesIO(self.gh.tarball(sha)), work)
            stack_dir = os.path.join(root, stack.path)
            if os.path.islink(stack_dir) or not os.path.isdir(stack_dir):
                raise job.JobError(f"{stack.path} is not a directory of the commit")
            added = job.fill_mirror(cfg.tofu, stack_dir, cfg.mirror)
            if added:
                log(f"mirrored {', '.join(added)}")

            state_token, _ = self.bao.child_token("tofu-pr")
            reader, _ = self.bao.child_token("tofu-main", uses=1, ttl="60s")
            credential = self.bao.read_kv(cfg.openstack_credential, reader)
            os_token = keystone.issue_token(cfg.keystone_url, credential["id"], credential["secret"])
            del credential, reader
            session = aws.session(cfg.aws_config, cfg.aws_dir, "pr", config.JOB_CREDENTIALS_SECONDS)
            with open(stack.backend, encoding="utf-8") as file:
                backend = file.read()
            job.write_credentials(secrets_dir, {
                "BAO_TOKEN": state_token, "OS_TOKEN": os_token, "backend": backend,
                "AWS_ACCESS_KEY_ID": session["AccessKeyId"], "AWS_SECRET_ACCESS_KEY": session["SecretAccessKey"],
                "AWS_SESSION_TOKEN": session["SessionToken"]})

            sandbox = job.Sandbox(cfg.tofu, cfg.tofu_cli_config, cfg.openbao_address, cfg.s3_region,
                                  cfg.sandbox_allow + self.s3_ranges(), cfg.memory_max, cfg.runtime_max_sec,
                                  cfg.sandbox_hidden)
            result = subprocess.run(job.command(unit, sandbox, stack_dir, secrets_dir),
                                    capture_output=True, text=True, timeout=cfg.runtime_max_sec + 60, check=False)
            self.revoke(os_token)  # before anything is published
            os_token = None
            failed, plan, exit_code = job.read_outputs(state_dir)
            if failed is None and result.returncode != 0:
                failed = f"job (exit {result.returncode})"
            kept = os.path.join(cfg.plans_dir, unit)
            job.keep(state_dir, kept)
            self.prune_plans()
            if failed:
                self.gh.complete_check(check_id, "failure", f"tofu {failed} failed",
                                       f"`tofu {failed}` failed. The logs are on the runner: `{kept}`.")
                log(f"#{number} {sha[:12]} {stack.name}: {failed} failed")
            else:
                title, summary = job.summarize(plan, exit_code)
                self.gh.complete_check(check_id, "success", title, f"{summary}\n\nFull plan on the runner: `{kept}`.")
                log(f"#{number} {sha[:12]} {stack.name}: {title}")
            return True
        except Exception as error:  # the check run must not stay "in progress"
            log(f"#{number} {sha[:12]} {stack.name}: agent error {type(error).__name__}: {error}")
            try:
                self.gh.complete_check(check_id, "failure", AGENT_ERROR,  # public: no detail (ARNs, paths)
                                       f"The agent failed ({type(error).__name__}); the details are in its journal "
                                       f"on the runner. Tried again in {RETRY_AFTER // 60} minutes.")
            except Exception as report:
                log(f"#{number}: the check run could not be completed: {type(report).__name__}")
            return False
        finally:
            if os_token:
                self.revoke(os_token)
            subprocess.run(["systemctl", "stop", unit], capture_output=True, check=False)
            for path in (secrets_dir, work, state_dir):
                shutil.rmtree(path, ignore_errors=True)
            link = os.path.join("/var/lib/akasha-job", unit)
            if os.path.islink(link):
                os.unlink(link)

    def revoke(self, os_token):
        try:
            keystone.revoke_token(self.cfg.keystone_url, os_token)
        except Exception as error:
            log(f"revoking the job's Keystone token failed: {type(error).__name__}")

    def prune_plans(self):
        """Keep the newest KEEP_PLANS kept plans."""
        entries = sorted(glob.glob(os.path.join(self.cfg.plans_dir, f"{UNIT_PREFIX}*")), key=os.path.getmtime)
        for path in entries[:-KEEP_PLANS]:
            shutil.rmtree(path, ignore_errors=True)

    # --- Heartbeat ---------------------------------------------------------------------------

    def ping(self, failure=None):
        try:
            with open(self.cfg.heartbeat_url_file, encoding="ascii") as file:
                url = file.read().strip()
            web.request("POST", url + ("/fail" if failure else ""), body=(failure or "ok").encode()[:1000])
        except Exception as error:  # never let the heartbeat stop the agent
            log(f"heartbeat failed: {type(error).__name__}")


def stop(signum, frame):
    raise SystemExit(0)  # so that a job's `finally` revokes and removes what it made


def main(argv=None):
    if sys.version_info < (3, 13, 4):
        sys.exit("Python 3.13.4 or later is needed (tarfile's data filter fixes, CVE-2025-4517)")
    argv = sys.argv[1:] if argv is None else argv
    cfg = config.load(argv[0] if argv else "/etc/akasha/runner-agent/agent.json")
    os.umask(0o077)
    signal.signal(signal.SIGTERM, stop)
    agent = Agent(cfg)
    agent.clean_start()
    log(f"{ID} started: {cfg.repository}, stacks {', '.join(stack.name for stack in cfg.stacks)}")
    while True:
        try:
            agent.cycle()
            agent.ping()
        except Exception as error:
            log(f"cycle failed: {type(error).__name__}: {error}")
            agent.ping(f"{type(error).__name__}: {error}")
        time.sleep(cfg.poll_seconds)
