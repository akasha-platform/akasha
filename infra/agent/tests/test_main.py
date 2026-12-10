"""The agent's loop with a fake GitHub and a stubbed job: what gets planned, when, and once."""

import unittest

from akasha_agent import config, main

OWNER, RENOVATE = 180307214, 29139614
STACK = config.Stack("l2", "infra/opentofu/live/l2-openstack-resources", "/etc/backend")
CFG = config.Config(
    github_api="https://api.github.com", app_id=6134469, installation_id=190882048, repository="org/repo",
    owner_id=OWNER, renovate_id=RENOVATE, stacks=(STACK,), openbao_address="https://bao", approle_dir="/a",
    github_key="github-app", openstack_credential="kv/data/x", keystone_url="https://ks", aws_config="/c",
    aws_dir="/d", tofu="/usr/local/bin/tofu", tofu_cli_config="/etc/akasha/tofurc", mirror="/m", work_dir="/w",
    plans_dir="/p", sandbox_allow=(), sandbox_hidden=(), s3_region="eu-west-3", memory_max="300M",
    runtime_max_sec=780, heartbeat_url_file="/h", poll_seconds=60)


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


class Settings(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
