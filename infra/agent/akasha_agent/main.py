"""The agent's loop (ADR-0071, ADR-0072), one job at a time: plan main's head and apply that
plan on the owner's `/apply <sha> <plan>`; once a night, a drift plan of main reported to
healthchecks.io; poll the pull requests and plan what is due; report each plan and apply as a
check run (a skipped one when the stack is untouched); ping healthchecks.io after each cycle
and, while a job runs, every minute."""

import glob
import io
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime

from . import aws, config, github, job, keystone, openbao, policy, web

ID = "akasha-ci-agent"
AGENT_ERROR = "Agent error"
SKIPPED = "Not changed"
RETRY_AFTER = 600  # seconds before a commit whose plan failed for the agent's own reasons is tried again
KEEP_PLANS = 100
RECHECK_WAITING = 300  # seconds between two reads of a waiting pull request's comments
PING_EVERY = 60  # seconds between two pings while a job runs (an apply may take 45 minutes)
RUN_DIR = "/run/akasha-agent"
STATE_ROOT = "/var/lib/private/akasha-job"
UNIT_PREFIX = "akasha-job-"
STATE_POLICY = "tofu-l2-state"  # tofu-main's policies without its read of tofu-l2's credential
REVOKE_POLICY = "token-revoke-self"  # so that a job's token revokes itself at the end (B26)
# A job's credentials: token role, its policies, the token's TTL, the AWS profile and session.
KINDS = {
    "pr": ("tofu-pr", None, None, "pr", config.JOB_CREDENTIALS_SECONDS),
    "main": ("tofu-main", (STATE_POLICY, REVOKE_POLICY), f"{config.JOB_CREDENTIALS_SECONDS}s", "main",
             config.JOB_CREDENTIALS_SECONDS),
    "apply": ("tofu-main", (STATE_POLICY, REVOKE_POLICY), f"{config.APPLY_CREDENTIALS_SECONDS}s", "main",
              config.APPLY_CREDENTIALS_SECONDS),
}
SCRIPTS = {"pr": job.SCRIPT, "main": job.MAIN_SCRIPT, "apply": job.APPLY_SCRIPT}
COMMENT_MAX = 60000
JOB_LINKS = "/var/lib/akasha-job"  # systemd's links to the jobs' private state directories


def log(message):
    """One line in the journal of akasha-agent.service; names from a pull request cannot add lines."""
    print("".join(char if char.isprintable() else "?" for char in str(message)), flush=True)


def plan_comment(sha, digest, summary, made):
    """The comment on the merged pull request: the plan's summary and the exact command, which
    names the plan file (the first hex of its SHA-256) as well as the commit."""
    until = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(made + policy.PLAN_MAX_AGE))
    command = f"/apply {sha} {digest[:policy.PLAN_ID]}"
    tail = (f"\n\nTo apply exactly this plan, comment:\n\n```\n{command}\n```\n\nValid until {until}, "
            f"while this commit is `main`'s head. The full plan is on the runner; `/plan {sha}` plans again.")
    head = f"The plan of `main` at {sha}:\n\n"
    room = COMMENT_MAX - len(head) - len(tail)
    if len(summary) > room:  # GitHub refuses a comment over 65,536 characters
        summary = summary[:room - 40] + "\n```\n… (cut: the full plan is on the runner)"
    return head + summary + tail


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
        self.main_head = {}  # stack name -> main's commit planned during this run
        self.pending = {}  # stack name -> main's plan with changes, waiting for /apply
        self.handled = set()  # ids of the /apply and /plan comments already answered
        self.drift_done = None  # the local date of the last drift plan reported
        self.drift_retry = 0.0  # time before which a drift plan that hit an agent error is not tried again

    # --- Start ------------------------------------------------------------------------------

    def clean_start(self):
        """Nothing survives a stop: jobs, their secrets, work and state directories, main's plan
        (planned again). Only the log of an apply left by a killed agent is kept (B27). A check
        run still "in progress" is closed when its commit is looked at (there is only one agent)."""
        subprocess.run(["systemctl", "stop", f"{UNIT_PREFIX}*"], capture_output=True, check=False)
        for path in glob.glob(f"{STATE_ROOT}/{UNIT_PREFIX}*-apply-*"):
            self.keep(os.path.basename(path))
        for pattern in (f"{RUN_DIR}/*", f"{self.cfg.work_dir}/*", f"{STATE_ROOT}/*", f"{JOB_LINKS}/*",
                        f"{self.cfg.main_dir}/*"):
            for path in glob.glob(pattern):
                if os.path.islink(path) or not os.path.isdir(path):
                    os.unlink(path)
                else:
                    shutil.rmtree(path, ignore_errors=True)

    # --- One cycle --------------------------------------------------------------------------

    def cycle(self):
        try:
            self.bao.revoke_retired()  # no job runs between cycles
        except Exception as error:
            log(f"revoking the agent's earlier token failed: {type(error).__name__}: {error}")
        try:
            self.watch_main()
        except Exception as error:  # main's trouble never stops the pull requests' plans
            log(f"main: {type(error).__name__}: {error}")
        self.watch_drift()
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

    # --- main (ADR-0072) ----------------------------------------------------------------------

    def watch_main(self):
        """Plan main's head when it changed (or after an apply or /plan), then answer the
        owner's /apply or /plan on the merged pull request of a plan with changes."""
        head = self.gh.branch_head("main")
        for stack in self.cfg.stacks:
            key = (head, f"main:{stack.name}")
            if self.main_head.get(stack.name) != head and self.retry.get(key, 0) <= time.time():
                self.close_interrupted(head, stack)
                log(f"main {head[:12]} {stack.name}: planning")
                if self.plan_main(head, stack):
                    self.main_head[stack.name] = head
                    self.retry.pop(key, None)
                else:
                    self.retry[key] = time.time() + RETRY_AFTER
                self.ping()
            pending = self.pending.get(stack.name)
            if pending:
                self.answer(stack, pending, head)

    def close_interrupted(self, sha, stack):
        """A plan or apply of main still "in progress" was left by a stop (one job at a time)."""
        for name in (stack.check_name, stack.apply_name):
            for run in self.gh.check_runs(sha, name):
                if run.get("status") != "completed":
                    self.gh.complete_check(run["id"], "failure", "Interrupted", "The agent stopped during this job.")

    def plan_main(self, sha, stack):
        """Plan main's head with the state locked; keep a plan with changes (only the latest)
        and comment it on the merged pull request. True when done; False after an agent error or
        a failure of tofu (a lock held, a provider down), tried again after RETRY_AFTER."""
        self.drop_plan(stack)
        unit = f"{UNIT_PREFIX}{stack.name}-main-{sha[:12]}-{int(time.time())}"
        work = os.path.join(self.cfg.work_dir, f"main-{stack.name}")  # the same path for the apply
        check_id = self.gh.create_check(sha, stack.check_name, "Planning", f"{ID} is planning `{stack.path}` on main.")
        try:
            failed, plan, exit_code, kept = self.outcome(unit, self.run("main", unit, sha, stack, work))
            digest, made, path = None, time.time(), os.path.join(self.cfg.main_dir, f"{stack.name}.tfplan")
            if not failed and exit_code == 2:
                os.makedirs(self.cfg.main_dir, mode=0o700, exist_ok=True)
                digest = job.take_plan(os.path.join(STATE_ROOT, unit), path)
                if digest is None:
                    raise job.JobError("the plan of main left no plan file")
            title, summary = self.report(check_id, failed, plan, exit_code, kept)
            log(f"main {sha[:12]} {stack.name}: {title}")
            if failed:
                return False
            if digest is None:
                return True
            number = self.gh.merged_pull(sha)
            if number is None:
                log(f"main {sha[:12]} {stack.name}: no merged pull request, the plan cannot be applied")
                return True
            posted = self.gh.add_comment(number, plan_comment(sha, digest, summary, made))
            self.pending[stack.name] = {"sha": sha, "made": made, "path": path, "digest": digest,
                                        "pull": number, "posted": posted["created_at"]}
            return True
        except Exception as error:
            self.agent_error(check_id, f"main {sha[:12]} {stack.name}", error, retried=True)
            return False
        finally:
            self.clean(unit, work)

    def answer(self, stack, pending, head):
        """The first new /apply or /plan of the owner on the merged pull request, if any."""
        for comment in self.gh.comments(pending["pull"]):
            if comment.get("id") in self.handled:
                continue
            command = policy.main_command(comment, self.cfg.owner_id, pending["posted"])
            if command is None:
                continue
            self.handled.add(comment["id"])
            verb, sha, plan_id = command
            if verb == "apply":
                self.apply(stack, pending, comment, sha, plan_id)
            elif sha == head:
                self.gh.react(comment["id"], "eyes")
                self.main_head.pop(stack.name, None)  # planned again in the next cycle
            else:
                self.refuse(pending, comment, "it names another commit than main's head")
            return

    def apply(self, stack, pending, comment, sha, plan_id):
        """Apply main's kept plan once, if every condition of ADR-0072 holds just before. Every
        command gets an answer: a reaction, and a reply when it is refused or the agent fails."""
        try:
            self.gh.react(comment["id"], "eyes")
            current = self.gh.comment(comment["id"])
            try:
                digest_ok = job.digest(pending["path"]) == pending["digest"]
            except OSError:
                digest_ok = False
            reason = policy.apply_refusal(sha, plan_id, pending["sha"], pending["digest"], self.gh.branch_head("main"),
                                          time.time() - pending["made"], digest_ok)
            if reason is None and (current is None or current.get("body") != comment.get("body")
                                   or current.get("updated_at") != comment.get("created_at")):
                reason = "the comment was edited or deleted"
        except Exception as error:
            log(f"main {sha[:12]} {stack.name}: agent error before the apply {type(error).__name__}: {error}")
            reason, current = f"the agent failed before the apply ({type(error).__name__}); comment again", comment
        if reason:
            self.refuse(pending, comment if current else None, reason)
            return
        # Consumed whatever happens next: an apply is never retried, main is planned again.
        del self.pending[stack.name]
        self.main_head.pop(stack.name, None)
        unit = f"{UNIT_PREFIX}{stack.name}-apply-{sha[:12]}-{int(time.time())}"
        work = os.path.join(self.cfg.work_dir, f"main-{stack.name}")
        check_id = None
        log(f"main {sha[:12]} {stack.name}: applying, /apply by the owner")
        try:
            check_id = self.gh.create_check(sha, stack.apply_name, "Applying",
                                            f"{ID} is applying main's plan of `{stack.path}`.")
            try:
                status = self.run("apply", unit, sha, stack, work, plan=(pending["path"], pending["digest"]))
            finally:
                kept = self.keep(unit)  # an interrupted apply too: its log says what it changed (B27)
            failed, title = job.read_applied(os.path.join(STATE_ROOT, unit))
            if failed is None and status != 0:
                failed = f"job (exit {status})"
            if failed:
                self.gh.complete_check(check_id, "failure", f"tofu {failed} failed",
                                       f"`tofu {failed}` failed. It is not retried: main is planned again. "
                                       f"The logs are on the runner: `{kept}`.")
                self.gh.react(comment["id"], "-1")
                log(f"main {sha[:12]} {stack.name}: apply, {failed} failed")
            else:
                self.gh.complete_check(check_id, "success", title, f"{title}\n\nThe log is on the runner: `{kept}`.")
                self.gh.react(comment["id"], "rocket")
                log(f"main {sha[:12]} {stack.name}: {title}")
        except Exception as error:
            self.agent_error(check_id, f"main {sha[:12]} {stack.name} apply", error, retried=False)
            for answer in (lambda: self.gh.react(comment["id"], "-1"),
                           lambda: self.gh.add_comment(pending["pull"], f"The apply failed: the agent's error "
                                                       f"({type(error).__name__}). Not retried: main is planned again.")):
                try:
                    answer()
                except Exception:
                    pass
        finally:
            self.clean(unit, work)
            self.drop_plan(stack)

    def refuse(self, pending, comment, reason):
        log(f"main: a command refused, {reason}")
        try:
            if comment is not None:
                self.gh.react(comment["id"], "-1")
            self.gh.add_comment(pending["pull"], f"Refused: {reason}. `/plan <sha>` with main's head plans it again.")
        except Exception as error:
            log(f"main: the refusal could not be posted: {type(error).__name__}")

    def drop_plan(self, stack):
        """Only the latest plan of main is kept, and only while it waits for /apply."""
        self.pending.pop(stack.name, None)
        path = os.path.join(self.cfg.main_dir, f"{stack.name}.tfplan")
        if os.path.lexists(path):
            os.unlink(path)

    # --- The nightly drift plan (ADR-0072) -----------------------------------------------------

    def drift_due(self, now):
        local = datetime.fromtimestamp(now, self.cfg.zone)
        return (local.strftime("%H:%M") >= self.cfg.drift_time and local.date() != self.drift_done
                and now >= self.drift_retry)

    def watch_drift(self, now=None):
        """Once a night (and once after a start past the hour): plan main's head as a pull
        request is planned (no lock, read-only credentials), never apply; no change pings
        akasha-l2-drift, a change or a failure of tofu pings its /fail. An agent error is tried
        again after RETRY_AFTER; healthchecks.io notices a night without a ping."""
        now = time.time() if now is None else now
        if not self.drift_due(now):
            return
        try:
            head = self.gh.branch_head("main")
            found = [report for stack in self.cfg.stacks if (report := self.drift(head, stack))]
        except Exception as error:
            log(f"drift: agent error {type(error).__name__}: {error}")
            self.drift_retry = time.time() + RETRY_AFTER
            return
        self.drift_done = datetime.fromtimestamp(now, self.cfg.zone).date()
        if found:
            log(f"drift: main {head[:12]} differs from the infrastructure")
            self.ping("\n\n".join(found) + "\n\nA merge not applied yet shows here too.",
                      self.cfg.drift_url_file, limit=10000)
        else:
            log(f"drift: none at main {head[:12]}")
            self.ping(url_file=self.cfg.drift_url_file, body=f"No change at main {head[:12]}.")

    def drift(self, head, stack):
        """None when the infrastructure matches main's head, else the report's text."""
        unit = f"{UNIT_PREFIX}{stack.name}-drift-{head[:12]}-{int(time.time())}"
        work = os.path.join(self.cfg.work_dir, unit)
        try:
            failed, plan, exit_code, kept = self.outcome(unit, self.run("pr", unit, head, stack, work))
        finally:
            self.clean(unit, work)
        if failed:
            return f"{stack.name}: tofu {failed} failed on main {head[:12]}. The logs are on the runner: {kept}"
        if exit_code == 0:
            return None
        _, summary = job.summarize(plan, exit_code)
        # healthchecks.io leaves a body holding ``` out of its Discord message (its Slack
        # transport): the report drops the check run's Markdown fences (addresses hold no `).
        summary = "\n".join(line for line in summary.splitlines() if line != "```")
        return f"{stack.name}, main {head[:12]}: {summary}\nThe full plan is on the runner: {kept}"

    # --- One job ----------------------------------------------------------------------------

    def s3_ranges(self):
        fetched, ranges = self.s3
        if time.time() - fetched > 86400 or not ranges:
            self.s3 = (time.time(), tuple(aws.s3_ranges(self.cfg.s3_region)))
        return self.s3[1]

    def plan(self, number, sha, stack):
        """Plan a pull request's commit; True when the result is the plan's (success or tofu's
        failure), False after an agent error (to be retried)."""
        unit = f"{UNIT_PREFIX}{stack.name}-{number}-{sha[:12]}-{int(time.time())}"
        work = os.path.join(self.cfg.work_dir, unit)
        check_id = self.gh.create_check(sha, stack.check_name, "Planning", f"{ID} is planning `{stack.path}`.")
        try:
            failed, plan, exit_code, kept = self.outcome(unit, self.run("pr", unit, sha, stack, work))
            title, _ = self.report(check_id, failed, plan, exit_code, kept)
            log(f"#{number} {sha[:12]} {stack.name}: {title}")
            return True
        except Exception as error:
            self.agent_error(check_id, f"#{number} {sha[:12]} {stack.name}", error, retried=True)
            return False
        finally:
            self.clean(unit, work)

    def run(self, kind, unit, sha, stack, work, plan=None):
        """Unpack the commit, give the job its credentials and run it in its sandbox; returns
        the job's exit status. The caller reads the state directory, then calls clean()."""
        cfg = self.cfg
        os.makedirs(work)
        os.chmod(work, 0o755)  # the agent's umask is 077; the job's dynamic user reads this tree
        root = job.extract(io.BytesIO(self.gh.tarball(sha)), work)
        stack_dir = os.path.join(root, stack.path)
        if os.path.islink(stack_dir) or not os.path.isdir(stack_dir):
            raise job.JobError(f"{stack.path} is not a directory of the commit")
        added = job.fill_mirror(cfg.tofu, stack_dir, cfg.mirror)
        if added:
            log(f"mirrored {', '.join(added)}")
        if plan is not None:  # main's plan, encrypted by OpenTofu: the job's user reads it
            path, digest = plan
            with open(path, "rb") as file:
                data = file.read()
            if job.sha256(data) != digest:
                raise job.JobError("the plan file changed on the runner")
            job.write_private(os.path.join(stack_dir, job.APPLY_PLAN), data, 0o644)

        role, policies, ttl, profile, seconds = KINDS[kind]
        if kind == "apply":
            self.bao.relogin()  # the job's token dies with the agent's: a whole hour ahead
        state_token, _ = self.bao.child_token(role, ttl=ttl, policies=policies)
        os_token = None
        secrets_dir = os.path.join(RUN_DIR, unit)
        try:  # from the job's first token on, so that a failure before the job revokes it too
            session = aws.session(cfg.aws_config, cfg.aws_dir, profile, seconds)
            with open(stack.backend, encoding="utf-8") as file:
                backend = file.read()
            reader, _ = self.bao.child_token("tofu-main", uses=1, ttl="60s")
            credential = self.bao.read_kv(cfg.openstack_credential, reader)
            os_token = keystone.issue_token(cfg.keystone_url, credential["id"], credential["secret"])  # the last step
            del credential, reader
            job.write_credentials(secrets_dir, {
                "BAO_TOKEN": state_token, "OS_TOKEN": os_token, "backend": backend,
                "AWS_ACCESS_KEY_ID": session["AccessKeyId"], "AWS_SECRET_ACCESS_KEY": session["SecretAccessKey"],
                "AWS_SESSION_TOKEN": session["SessionToken"]})
            runtime = cfg.apply_runtime_max_sec if kind == "apply" else cfg.runtime_max_sec
            sandbox = job.Sandbox(cfg.tofu, cfg.tofu_cli_config, cfg.openbao_address, cfg.s3_region,
                                  cfg.sandbox_allow + self.s3_ranges(), cfg.memory_max, runtime, cfg.sandbox_hidden)
            argv = job.command(unit, sandbox, stack_dir, secrets_dir, SCRIPTS[kind], graceful=kind == "apply")
            return self.wait(argv, runtime + job.STOP_SECONDS + 60)
        finally:
            # The job first (an interrupted apply finishes its calls with its token), then the
            # token, before anything is published.
            subprocess.run(["systemctl", "stop", unit], capture_output=True, check=False)
            self.revoke(os_token, state_token)
            shutil.rmtree(secrets_dir, ignore_errors=True)

    def wait(self, argv, timeout):
        """Run the job's systemd-run and wait for it, pinging healthchecks.io every minute."""
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + timeout
        while True:
            try:
                return process.wait(timeout=PING_EVERY)
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:  # systemd-run outlived the unit's own limits
                    process.kill()
                    process.wait()
                    raise job.JobError("the job did not end within its runtime")
                self.ping()

    def outcome(self, unit, status):
        """(failed step or None, plan JSON, tofu's exit code, kept directory) of a plan job."""
        state_dir = os.path.join(STATE_ROOT, unit)
        failed, plan, exit_code = job.read_outputs(state_dir)
        if failed is None and status != 0:
            failed = f"job (exit {status})"
        return failed, plan, exit_code, self.keep(unit)

    def keep(self, unit):
        """Copy a job's logs out of its state directory, which clean() removes; returns the copy."""
        kept = os.path.join(self.cfg.plans_dir, unit)
        job.keep(os.path.join(STATE_ROOT, unit), kept)
        self.prune_plans()
        return kept

    def report(self, check_id, failed, plan, exit_code, kept):
        """Complete a plan's check run; returns (title, summary)."""
        if failed:
            title = f"tofu {failed} failed"
            self.gh.complete_check(check_id, "failure", title, f"`tofu {failed}` failed. The logs are on the runner: `{kept}`.")
            return title, title
        title, summary = job.summarize(plan, exit_code)
        self.gh.complete_check(check_id, "success", title, f"{summary}\n\nFull plan on the runner: `{kept}`.")
        return title, summary

    def agent_error(self, check_id, label, error, retried):
        log(f"{label}: agent error {type(error).__name__}: {error}")
        if check_id is None:
            return
        after = f"Tried again in {RETRY_AFTER // 60} minutes." if retried else "Not retried: main is planned again."
        try:
            self.gh.complete_check(check_id, "failure", AGENT_ERROR,  # public: no detail (ARNs, paths)
                                   f"The agent failed ({type(error).__name__}); the details are in its journal "
                                   f"on the runner. {after}")
        except Exception as report:
            log(f"{label}: the check run could not be completed: {type(report).__name__}")

    def clean(self, unit, work):
        subprocess.run(["systemctl", "stop", unit], capture_output=True, check=False)
        for path in (os.path.join(RUN_DIR, unit), work, os.path.join(STATE_ROOT, unit)):
            shutil.rmtree(path, ignore_errors=True)
        link = os.path.join(JOB_LINKS, unit)
        if os.path.islink(link):
            os.unlink(link)

    def revoke(self, os_token, state_token):
        """The job's Keystone token, then its OpenBao token; a failure is logged and the token
        left to expire (B26: the AWS session cannot be revoked alone, it expires)."""
        try:
            if os_token is not None:
                keystone.revoke_token(self.cfg.keystone_url, os_token)
        except Exception as error:
            log(f"revoking the job's Keystone token failed: {type(error).__name__}")
        try:
            self.bao.revoke_self(state_token)
        except Exception as error:
            log(f"revoking the job's OpenBao token failed: {type(error).__name__}: {error}")

    def prune_plans(self):
        """Keep the newest KEEP_PLANS kept plans."""
        entries = sorted(glob.glob(os.path.join(self.cfg.plans_dir, f"{UNIT_PREFIX}*")), key=os.path.getmtime)
        for path in entries[:-KEEP_PLANS]:
            shutil.rmtree(path, ignore_errors=True)

    # --- Heartbeat ---------------------------------------------------------------------------

    def ping(self, failure=None, url_file=None, limit=1000, body="ok"):
        """A ping of a healthchecks.io check (the agent's heartbeat by default), or its /fail with
        `failure` as the body."""
        try:
            with open(url_file or self.cfg.heartbeat_url_file, encoding="ascii") as file:
                url = file.read().strip()
            web.request("POST", url + ("/fail" if failure else ""), body=(failure or body).encode()[:limit])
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
