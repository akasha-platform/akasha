"""The agent's loop with a fake GitHub and a stubbed job: what gets planned, when, and once."""

import glob
import os
import re
import shutil
import stat
import tempfile
import time
import unittest

from akasha_agent import config, job, main

OWNER, RENOVATE = 180307214, 29139614
STACK = config.Stack("l2", "infra/opentofu/live/l2-openstack-resources", "/etc/backend")
CFG = config.Config(
    github_api="https://api.github.com", app_id=6134469, installation_id=190882048, repository="org/repo",
    owner_id=OWNER, renovate_id=RENOVATE, stacks=(STACK,), openbao_address="https://bao", approle_dir="/a",
    github_key="github-app", openstack_credential="kv/data/x", keystone_url="https://ks", aws_config="/c",
    aws_dir="/d", tofu="/usr/local/bin/tofu", tofu_cli_config="/etc/akasha/tofurc", mirror="/m", work_dir="/w",
    plans_dir="/p", sandbox_allow=(), sandbox_hidden=(), s3_region="eu-west-3", memory_max="300M",
    runtime_max_sec=780, apply_runtime_max_sec=2700, heartbeat_url_file="/h", poll_seconds=60,
    drift_url_file="/dh", drift_time="03:00", drift_timezone="Europe/Paris")


def sha(n):
    return f"{n:040x}"


def pull(number, author=OWNER, updated="t1"):
    return {"number": number, "user": {"id": author}, "updated_at": updated,
            "head": {"sha": sha(number), "repo": {"id": 1}}, "base": {"repo": {"id": 1}}}


class FakeGitHub:
    def __init__(self, pulls, comments=None, runs=None, broken=(), files=None):
        self.pulls, self.comments_by = pulls, comments or {}
        self.runs = runs or {}
        self.broken = set(broken)
        self.files = files or {}
        self.closed = []
        self.skipped = []
        self.comment_reads = 0
        self.head = sha(1000)

    def branch_head(self, branch):
        return self.head

    def open_pulls(self):
        return self.pulls

    def pull_files(self, number):
        if number in self.broken:
            raise RuntimeError("GitHub answered 500")
        return self.files.get(number, [f"{STACK.path}/main.tf"])

    def comments(self, number):
        self.comment_reads += 1
        return self.comments_by.get(number, [])

    def check_runs(self, head, name):
        return self.runs.get(head, [])

    def complete_check(self, check_id, conclusion, title, summary):
        self.closed.append((check_id, conclusion, title))

    def skip_check(self, head, name, title, summary):
        self.skipped.append(head)
        self.runs.setdefault(head, []).append({"id": 0, "status": "completed", "output": {"title": title}})


class Loop(unittest.TestCase):
    def agent(self, gh, outcome=True):
        agent = main.Agent(CFG)
        agent.gh = gh
        agent.planned = []
        agent.ping = lambda failure=None: None
        agent.main_head = {STACK.name: gh.head}  # main is not what these tests look at
        agent.watch_drift = lambda: None

        def plan(number, head, stack):
            agent.planned.append(number)
            return outcome

        agent.plan = plan
        return agent

    def test_owner_planned_once(self):
        agent = self.agent(FakeGitHub([pull(1)]))
        agent.cycle()
        agent.cycle()
        self.assertEqual(agent.planned, [1])

    def test_earlier_agent_token_revoked_before_any_job(self):
        agent = self.agent(FakeGitHub([pull(1)]))
        order = []

        def revoke_retired():
            order.append("revoke")
            raise RuntimeError("OpenBao answered 503")  # logged; the cycle goes on

        agent.bao.revoke_retired = revoke_retired
        agent.plan = lambda number, head, stack: order.append(number) or True
        agent.cycle()
        self.assertEqual(order, ["revoke", 1])

    def test_renovate_waits_then_plans_on_plan(self):
        gh = FakeGitHub([pull(2, RENOVATE)])
        agent = self.agent(gh)
        agent.cycle()
        agent.cycle()  # unchanged and looked at a moment ago: comments not read again
        self.assertEqual((agent.planned, gh.comment_reads), ([], 1))
        gh.comments_by[2] = [{"user": {"id": OWNER}, "body": f"/plan {sha(2)}", "created_at": "c", "updated_at": "c"}]
        gh.pulls = [pull(2, RENOVATE, updated="t2")]
        agent.cycle()
        self.assertEqual(agent.planned, [2])

    def test_already_planned_and_interrupted(self):
        done = {"id": 7, "status": "completed", "output": {"title": "No changes."}}
        stuck = {"id": 8, "status": "in_progress", "output": {"title": "Planning"}}
        gh = FakeGitHub([pull(3), pull(4)], runs={sha(3): [done], sha(4): [stuck]})
        agent = self.agent(gh)
        agent.cycle()
        self.assertEqual(agent.planned, [4])  # 3 already has a plan; 4's run was left by a stop
        self.assertEqual(gh.closed, [(8, "failure", "Interrupted")])

    def test_agent_error_is_retried_later(self):
        error = {"id": 9, "status": "completed", "output": {"title": main.AGENT_ERROR}}
        gh = FakeGitHub([pull(5)], runs={sha(5): [error]})
        agent = self.agent(gh, outcome=False)
        agent.cycle()
        agent.cycle()  # within RETRY_AFTER: not again
        self.assertEqual(agent.planned, [5])
        agent.retry = {key: 0 for key in agent.retry}
        agent.cycle()
        self.assertEqual(agent.planned, [5, 5])

    def test_one_bad_pull_does_not_stop_others(self):
        agent = self.agent(FakeGitHub([pull(10), pull(11)], broken={10}))
        agent.cycle()
        self.assertEqual(agent.planned, [11])

    def test_untouched_stack_is_skipped_once(self):
        gh = FakeGitHub([pull(14, RENOVATE), pull(15)], files={14: ["renovate.json"], 15: ["docs/a.md"]})
        agent = self.agent(gh)
        agent.cycle()
        agent.cycle()
        self.assertEqual((agent.planned, gh.skipped, gh.comment_reads), ([], [sha(14), sha(15)], 0))
        restarted = self.agent(gh)  # a restart: the check runs on GitHub are the record
        restarted.cycle()
        self.assertEqual(gh.skipped, [sha(14), sha(15)])

    def test_fork_changing_the_stack_gets_no_check(self):
        fork = pull(16)
        fork["head"]["repo"] = {"id": 99}
        gh = FakeGitHub([fork])
        agent = self.agent(gh)
        agent.cycle()
        self.assertEqual((agent.planned, gh.skipped), ([], []))  # the required check blocks it

    def test_fork_and_stranger_never(self):
        fork = pull(12)
        fork["head"]["repo"] = {"id": 99}
        agent = self.agent(FakeGitHub([fork, pull(13, author=4242)]))
        agent.cycle()
        self.assertEqual(agent.planned, [])


POSTED = "2026-12-10T12:00:00Z"


def owner_comment(cid, body, created="2026-12-10T12:05:00Z", author=OWNER, edited=False):
    return {"id": cid, "user": {"id": author}, "body": body, "created_at": created,
            "updated_at": "2026-12-10T13:00:00Z" if edited else created}


class MainGitHub(FakeGitHub):
    """main's side: the merged pull request #50, its comments, reactions and check runs."""

    def __init__(self):
        super().__init__([])
        self.merged = {self.head: 50}
        self.posted, self.reactions, self.checks = [], [], []
        self.deleted = set()

    def merged_pull(self, head):
        return self.merged.get(head)

    def add_comment(self, number, body):
        self.posted.append((number, body))  # GitHub's time: the first at POSTED, the next ones later
        return {"id": 1, "created_at": POSTED if len(self.posted) == 1 else f"2026-12-10T{12 + len(self.posted)}:00:00Z"}

    def comment(self, cid):
        if cid in self.deleted:
            return None
        return next(c for c in self.comments_by.get(50, []) if c["id"] == cid)

    def react(self, cid, content):
        self.reactions.append((cid, content))

    def create_check(self, head, name, title, summary):
        self.checks.append((head, name))
        return len(self.checks)

    def complete_check(self, check_id, conclusion, title, summary):
        self.closed.append((self.checks[check_id - 1][1], conclusion, title))


class Main(unittest.TestCase):
    """main's plan and /apply with the jobs replaced by what they would leave behind."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_root, main.STATE_ROOT = main.STATE_ROOT, os.path.join(self.tmp, "state")
        cfg = CFG.__class__(**{**CFG.__dict__, "plans_dir": os.path.join(self.tmp, "plans"),
                               "work_dir": os.path.join(self.tmp, "work")})
        self.gh = MainGitHub()
        self.agent = main.Agent(cfg)
        self.agent.gh = self.gh
        self.agent.ping = lambda failure=None: None
        self.agent.watch_drift = lambda: None
        self.agent.clean = lambda unit, work: shutil.rmtree(os.path.join(main.STATE_ROOT, unit), ignore_errors=True)
        self.jobs = []
        self.failed_step = None
        self.exit_code, self.apply_log = 2, "Apply complete! Resources: 0 added, 0 changed, 0 destroyed, 1 forgotten.\n"
        self.agent.run = self.fake_job

    def tearDown(self):
        main.STATE_ROOT = self.state_root

    def fake_job(self, kind, unit, head, stack, work, plan=None):
        """What a job leaves in its state directory."""
        self.jobs.append((kind, head, plan))
        state = os.path.join(main.STATE_ROOT, unit)
        os.makedirs(state)
        changes = '[{"address": "x.y", "change": {"actions": ["forget"]}}]' if self.exit_code == 2 else "[]"
        files = {"plan.exit": str(self.exit_code), "plan.tfplan": "encrypted plan",
                 "plan.json": f'{{"resource_changes": {changes}}}'}
        if kind == "apply":
            files = {"apply.log": self.apply_log}
        if self.failed_step:
            files = {"failed": self.failed_step}
        for name, text in files.items():
            with open(os.path.join(state, name), "w") as file:
                file.write(text)
        return 0

    def planned(self):
        self.agent.cycle()
        return self.agent.pending.get(STACK.name)

    def apply_cmd(self, head=None):
        return f"/apply {head or self.gh.head} {self.agent.pending[STACK.name]['digest'][:12]}"

    def command(self, *comments):
        self.gh.comments_by[50] = list(comments)
        self.agent.cycle()

    def test_no_changes_no_comment(self):
        self.exit_code = 0
        self.assertIsNone(self.planned())
        self.agent.cycle()
        self.assertEqual(([kind for kind, _, _ in self.jobs], self.gh.posted), (["main"], []))
        self.assertEqual(self.gh.closed, [("tofu-plan · l2", "success", "No changes.")])

    def test_plan_kept_and_commented(self):
        pending = self.planned()
        self.assertEqual((pending["pull"], pending["sha"], pending["posted"]), (50, self.gh.head, POSTED))
        self.assertEqual(job.digest(pending["path"]), pending["digest"])
        self.assertEqual(os.stat(pending["path"]).st_mode & 0o777, 0o600)
        self.assertIn(f"```\n/apply {self.gh.head} {pending['digest'][:12]}\n```", self.gh.posted[0][1])

    def test_no_merged_pull_request_cannot_be_applied(self):
        self.gh.merged = {}
        self.assertIsNone(self.planned())
        self.assertEqual(self.gh.posted, [])

    def test_apply_once_then_plan_again(self):
        pending = self.planned()
        self.command(owner_comment(7, self.apply_cmd()))
        self.assertEqual(self.jobs[1], ("apply", self.gh.head, (pending["path"], pending["digest"])))
        self.assertIn(("tofu-apply · l2", "success", "Applied: 0 added, 0 changed, 0 destroyed, 1 forgotten."),
                      self.gh.closed)
        self.assertEqual(self.gh.reactions, [(7, "eyes"), (7, "rocket")])
        self.assertFalse(os.path.exists(pending["path"]))
        self.agent.cycle()  # planned again; the same comment is never read twice
        self.assertEqual([kind for kind, _, _ in self.jobs], ["main", "apply", "main"])

    def test_failed_apply_not_retried(self):
        self.planned()
        self.apply_log = "Error: something\n"
        command = self.apply_cmd()
        self.command(owner_comment(7, command))
        self.assertIn(("tofu-apply · l2", "failure", "tofu no output failed"), self.gh.closed)
        self.assertEqual(self.gh.reactions[-1], (7, "-1"))
        self.gh.comments_by[50].append(owner_comment(8, command))
        self.agent.cycle()  # a new plan; the old /apply and a later one are older than its comment
        self.assertEqual([kind for kind, _, _ in self.jobs], ["main", "apply", "main"])

    def test_ignored_comments(self):
        self.planned()
        command = self.apply_cmd()
        self.command(owner_comment(2, command, created="2026-12-10T11:59:00Z"),  # before the plan
                     owner_comment(3, command, edited=True),
                     owner_comment(4, command, author=RENOVATE),
                     owner_comment(5, f"/apply {self.gh.head}"),  # without the plan
                     owner_comment(6, f"please {command}"))
        self.assertEqual(([kind for kind, _, _ in self.jobs], self.gh.reactions), (["main"], []))

    def refused(self, comment, reason):
        self.command(comment)
        self.assertEqual([kind for kind, _, _ in self.jobs], ["main"])
        self.assertEqual(self.gh.reactions[-1], (comment["id"], "-1"))
        self.assertIn(reason, self.gh.posted[-1][1])

    def test_refused_another_commit(self):
        self.planned()
        self.refused(owner_comment(7, self.apply_cmd(sha(999))), "another commit")

    def test_refused_another_plan(self):
        self.planned()
        self.refused(owner_comment(7, f"/apply {self.gh.head} {'0' * 12}"), "another plan")

    def test_refused_old_plan(self):
        self.planned()["made"] = time.time() - 86401
        self.refused(owner_comment(7, self.apply_cmd()), "older than 24 hours")

    def test_refused_changed_plan_file(self):
        path = self.planned()["path"]
        with open(path, "a") as file:
            file.write("x")
        self.refused(owner_comment(7, self.apply_cmd()), "plan file changed")

    def test_refused_deleted_comment(self):
        self.planned()
        self.gh.deleted.add(7)
        self.command(owner_comment(7, self.apply_cmd()))
        self.assertEqual([kind for kind, _, _ in self.jobs], ["main"])
        self.assertIn("edited or deleted", self.gh.posted[-1][1])

    def test_main_moved(self):
        self.planned()
        old = self.gh.head
        command = self.apply_cmd()
        self.gh.head = sha(1001)  # a new merge: a new plan replaces the old one
        self.command(owner_comment(7, command))
        self.assertEqual([(kind, head) for kind, head, _ in self.jobs], [("main", old), ("main", sha(1001))])
        self.assertIsNone(self.agent.pending.get(STACK.name))  # no merged pull request for the new head

    def test_plan_again_on_request(self):
        self.planned()
        self.command(owner_comment(7, f"/plan {self.gh.head}"))
        self.agent.cycle()
        self.assertEqual([kind for kind, _, _ in self.jobs], ["main", "main"])
        self.assertEqual(self.gh.reactions, [(7, "eyes")])

    def test_interrupted_apply_keeps_its_log(self):
        self.planned()
        unfinished = self.agent.run

        def interrupted(*args, **kwargs):
            unfinished(*args, **kwargs)
            raise SystemExit(0)  # the agent's SIGTERM, once the job is stopped

        self.agent.run, self.apply_log = interrupted, "x.y: Creation complete\n"
        with self.assertRaises(SystemExit):
            self.command(owner_comment(7, self.apply_cmd()))
        self.assertEqual(self.kept_logs(), ["x.y: Creation complete\n"])
        self.assertEqual(os.listdir(main.STATE_ROOT), [])

    def kept_logs(self):
        logs = []
        for path in glob.glob(os.path.join(self.tmp, "plans", "*-apply-*", "apply.log")):
            with open(path) as file:
                logs.append(file.read())
        return logs

    def test_restart_drops_the_plan(self):
        path = self.planned()["path"]
        left = os.path.join(main.STATE_ROOT, "akasha-job-l2-apply-abc-1")  # by a killed agent
        os.makedirs(left)
        with open(os.path.join(left, "apply.log"), "w") as file:
            file.write("x.y: Creating...\n")
        saved = main.RUN_DIR, main.JOB_LINKS, main.subprocess.run
        main.RUN_DIR, main.JOB_LINKS = os.path.join(self.tmp, "run"), os.path.join(self.tmp, "links")
        main.subprocess.run = lambda *a, **k: None  # no systemctl in a test
        try:
            self.agent.clean_start()  # only under the test's own directory
        finally:
            main.RUN_DIR, main.JOB_LINKS, main.subprocess.run = saved
        self.assertFalse(os.path.exists(path))
        self.assertEqual((self.kept_logs(), os.path.exists(left)), (["x.y: Creating...\n"], False))

    def test_main_moves_between_listing_and_apply(self):
        self.planned()
        heads = iter([self.gh.head, sha(1001)])
        self.gh.branch_head = lambda branch: next(heads)  # the cycle sees the old head, apply() the new one
        self.refused(owner_comment(7, self.apply_cmd()), "main has moved")

    def test_edited_between_listing_and_apply(self):
        self.planned()
        listed = owner_comment(7, self.apply_cmd())
        self.gh.comment = lambda cid: {**listed, "updated_at": "2026-12-10T12:06:00Z"}
        self.refused(listed, "edited or deleted")

    def test_github_error_before_apply_is_answered(self):
        self.planned()

        def broken(cid):
            raise RuntimeError("GitHub answered 502")

        self.gh.comment = broken
        self.refused(owner_comment(7, self.apply_cmd()), "the agent failed before the apply")

    def test_failed_plan_of_main_is_retried(self):
        self.failed_step = "plan"
        self.agent.cycle()
        self.agent.cycle()  # within RETRY_AFTER
        self.assertEqual(len(self.jobs), 1)
        self.agent.retry = {key: 0 for key in self.agent.retry}
        self.failed_step = None
        self.agent.cycle()
        self.assertEqual(len(self.jobs), 2)
        self.assertIsNotNone(self.agent.pending.get(STACK.name))

    def test_interrupted_runs_of_main_closed(self):
        self.gh.runs[self.gh.head] = [{"id": 1, "status": "in_progress"}]
        self.gh.checks = [(self.gh.head, "tofu-apply · l2")]
        self.planned()
        self.assertIn(("tofu-apply · l2", "failure", "Interrupted"), self.gh.closed)


class FakeBao:
    def __init__(self):
        self.calls, self.issued = [], 0

    def relogin(self):
        self.calls.append("relogin")

    def child_token(self, role, uses=None, ttl=None, policies=None):
        self.calls.append((role, uses, ttl, policies))
        self.issued += 1
        return f"token{self.issued}", "accessor"

    def read_kv(self, path, token):
        return {"id": "i", "secret": "s"}

    def revoke_self(self, token):
        self.calls.append(("revoke-self", token))


class Run(unittest.TestCase):
    """Agent.run() up to systemd-run: each kind's credentials, the plan file handed to an apply."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfg = CFG.__class__(**{**CFG.__dict__, "work_dir": os.path.join(self.tmp, "work")})
        self.agent = main.Agent(cfg)
        self.agent.bao = FakeBao()
        self.agent.s3_ranges = lambda: ()
        self.stack_dir = None
        self.events = []
        self.saved = (main.RUN_DIR, main.aws.session, main.keystone.issue_token, main.keystone.revoke_token,
                      main.job.extract, main.job.fill_mirror, main.subprocess.run)
        main.RUN_DIR = os.path.join(self.tmp, "run")
        main.aws.session = lambda config_path, key_dir, profile, seconds: (
            self.events.append(("aws", profile, seconds)) or
            {"AccessKeyId": "a", "SecretAccessKey": "b", "SessionToken": "c"})
        main.keystone.issue_token = lambda *args: "os-token"
        main.keystone.revoke_token = lambda url, token: self.events.append("revoke")
        main.job.fill_mirror = lambda *args: []
        main.subprocess.run = lambda argv, **kwargs: self.events.append(" ".join(argv[:2]))

        def extract(archive, work):
            root = os.path.join(work, "repo")
            self.stack_dir = os.path.join(root, STACK.path)
            os.makedirs(self.stack_dir)
            return root

        main.job.extract = extract
        self.agent.gh = type("G", (), {"tarball": lambda self, head: b""})()
        backend = os.path.join(self.tmp, "backend")
        with open(backend, "w") as file:
            file.write("bucket = x")
        self.stack = config.Stack("l2", STACK.path, backend)

        def wait(argv, timeout):
            self.events.append(("wait", timeout, "--property=KillSignal=SIGINT" in argv))
            return 0

        self.agent.wait = wait

    def tearDown(self):
        (main.RUN_DIR, main.aws.session, main.keystone.issue_token, main.keystone.revoke_token,
         main.job.extract, main.job.fill_mirror, main.subprocess.run) = self.saved

    def test_pull_request(self):
        self.agent.run("pr", "u1", sha(1), self.stack, os.path.join(self.tmp, "work", "u1"))
        self.assertEqual(self.agent.bao.calls, [("tofu-pr", None, None, None), ("tofu-main", 1, "60s", None),
                                                ("revoke-self", "token1")])  # the job's token, not the reader's (B26)
        self.assertIn(("aws", "pr", 900), self.events)
        self.assertEqual(self.events[-3:], [("wait", 780 + job.STOP_SECONDS + 60, False), "systemctl stop", "revoke"])

    def test_main_plan(self):
        self.agent.run("main", "u2", sha(1), self.stack, os.path.join(self.tmp, "work", "u2"))
        self.assertEqual(self.agent.bao.calls[0], ("tofu-main", None, "900s", ("tofu-l2-state", "token-revoke-self")))
        self.assertEqual(self.agent.bao.calls[-1], ("revoke-self", "token1"))
        self.assertIn(("aws", "main", 900), self.events)

    def test_apply(self):
        plan = os.path.join(self.tmp, "l2.tfplan")
        with open(plan, "wb") as file:
            file.write(b"encrypted")
        old = os.umask(0o077)
        try:
            self.agent.run("apply", "u3", sha(1), self.stack, os.path.join(self.tmp, "work", "u3"),
                           plan=(plan, job.sha256(b"encrypted")))
        finally:
            os.umask(old)
        self.assertEqual(self.agent.bao.calls[:2], ["relogin", ("tofu-main", None, "3600s",
                                                                ("tofu-l2-state", "token-revoke-self"))])
        self.assertEqual(self.agent.bao.calls[-1], ("revoke-self", "token1"))
        self.assertIn(("aws", "main", 3600), self.events)
        self.assertIn(("wait", 2700 + job.STOP_SECONDS + 60, True), self.events)
        copied = os.path.join(self.stack_dir, job.APPLY_PLAN)
        self.assertEqual(stat.S_IMODE(os.stat(copied).st_mode), 0o644)  # the job's dynamic user reads it

    def test_failure_before_the_job_revokes_its_token(self):
        def refused(*args):
            raise RuntimeError("AWS refused")

        main.aws.session = refused
        with self.assertRaises(RuntimeError):
            self.agent.run("pr", "u5", sha(1), self.stack, os.path.join(self.tmp, "work", "u5"))
        self.assertEqual(self.agent.bao.calls, [("tofu-pr", None, None, None), ("revoke-self", "token1")])
        self.assertNotIn("revoke", self.events)  # no Keystone token was issued

    def test_apply_refuses_a_changed_plan_file(self):
        plan = os.path.join(self.tmp, "l2.tfplan")
        with open(plan, "wb") as file:
            file.write(b"changed")
        with self.assertRaises(job.JobError):
            self.agent.run("apply", "u4", sha(1), self.stack, os.path.join(self.tmp, "work", "u4"),
                           plan=(plan, job.sha256(b"encrypted")))
        self.assertEqual(self.agent.bao.calls, [])  # refused before any credential


def paris(text):
    """A time in seconds from Paris's local time "YYYY-MM-DD HH:MM" (December: UTC+1)."""
    from datetime import datetime, timedelta, timezone
    return (datetime.fromisoformat(text).replace(tzinfo=timezone(timedelta(hours=1)))).timestamp()


class Drift(unittest.TestCase):
    """The nightly drift plan with its job replaced by what tofu would leave behind."""

    def setUp(self):
        self.agent = main.Agent(CFG)
        self.agent.gh = FakeGitHub([])
        self.pings, self.jobs, self.result = [], [], ("none", 0)
        self.agent.ping = lambda failure=None, url_file=None, limit=1000, body="ok": self.pings.append(
            (url_file, "fail" if failure else "ok", failure or body))
        self.agent.clean = lambda unit, work: None

        def drift(head, stack):
            self.jobs.append(head)
            kind, value = self.result
            if kind == "error":
                raise RuntimeError("OpenBao answered 503")
            return value

        self.agent.drift = drift

    def test_once_a_night_after_the_hour(self):
        self.result = ("ok", None)
        self.agent.watch_drift(paris("2026-12-11 02:59"))
        self.assertEqual(self.jobs, [])
        self.agent.watch_drift(paris("2026-12-11 03:00"))
        self.agent.watch_drift(paris("2026-12-11 23:59"))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.pings, [("/dh", "ok", f"No change at main {sha(1000)[:12]}.")])
        self.agent.watch_drift(paris("2026-12-12 03:01"))
        self.assertEqual(len(self.jobs), 2)

    def test_a_change_fails_the_check_every_night(self):
        self.result = ("change", "l2, main abc: Plan: 0 to add, 1 to change, 0 to destroy.")
        self.agent.watch_drift(paris("2026-12-11 03:00"))
        self.agent.watch_drift(paris("2026-12-12 03:00"))
        self.assertEqual([(url, state) for url, state, _ in self.pings], [("/dh", "fail"), ("/dh", "fail")])
        self.assertIn("1 to change", self.pings[0][2])

    def test_agent_error_tried_again_without_a_ping(self):
        self.result = ("error", None)
        start = paris("2026-12-11 03:00")
        self.agent.watch_drift(start)
        self.agent.watch_drift(start + 60)  # within RETRY_AFTER
        self.assertEqual((len(self.jobs), self.pings), (1, []))
        self.agent.drift_retry = 0
        self.result = ("ok", None)
        self.agent.watch_drift(start + 120)
        self.assertEqual(len(self.jobs), 2)

    def test_drift_of_a_stack(self):
        agent = main.Agent(CFG)
        agent.clean = lambda unit, work: None
        agent.run = lambda kind, unit, head, stack, work: self.jobs.append(kind) or 0
        outcomes = iter([(None, {"resource_changes": []}, 0, "/p/u1"),
                         (None, {"resource_changes": [{"address": "a.b", "change": {"actions": ["update"]}}]}, 2,
                          "/p/u2"),
                         ("plan", None, None, "/p/u3")])
        agent.outcome = lambda unit, status: next(outcomes)
        self.assertIsNone(agent.drift(sha(1), STACK))
        report = agent.drift(sha(1), STACK)
        self.assertIn("\n~ a.b\n", report)
        self.assertNotIn("`", report)  # Discord shows no body holding ``` (healthchecks.io)
        self.assertIn("tofu plan failed", agent.drift(sha(1), STACK))
        self.assertEqual(self.jobs, ["pr", "pr", "pr"])  # the pull requests' credentials: no lock, read-only


class Settings(unittest.TestCase):
    def test_the_agent_outlives_the_stop_of_an_apply(self):
        unit = os.path.join(os.path.dirname(__file__), "../../ansible/roles/runner_agent/templates/akasha-agent.service.j2")
        with open(unit, encoding="utf-8") as file:
            seconds = int(re.search(r"^TimeoutStopSec=(\d+)$", file.read(), re.MULTILINE).group(1))
        self.assertGreaterEqual(seconds, job.STOP_SECONDS + 2 * 30)  # then two revocations (web.request's timeout)

    def test_runtime_must_fit_the_credentials(self):
        import json
        import tempfile
        raw = {key: value for key, value in CFG.__dict__.items()}
        raw["stacks"] = [STACK.__dict__]
        raw["sandbox_allow"], raw["sandbox_hidden"] = [], []
        raw["runtime_max_sec"] = 900
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
            json.dump(raw, file)
        with self.assertRaises(ValueError):
            config.load(file.name)
        raw["runtime_max_sec"], raw["apply_runtime_max_sec"] = 780, 3001
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
            json.dump(raw, file)
        with self.assertRaises(ValueError):
            config.load(file.name)
        raw["apply_runtime_max_sec"] = 2700
        for key, value in (("drift_time", "3:00"), ("drift_time", "24:00"), ("drift_timezone", "Mars/Olympus")):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
                json.dump({**raw, key: value}, file)
            with self.assertRaises(Exception, msg=value):  # ValueError, ZoneInfoNotFoundError
                config.load(file.name)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
            json.dump(raw, file)
        self.assertEqual(config.load(file.name).drift_time, "03:00")


if __name__ == "__main__":
    unittest.main()
