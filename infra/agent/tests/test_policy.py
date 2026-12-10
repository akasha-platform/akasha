import unittest

from akasha_agent import policy

OWNER, RENOVATE, OTHER = 180307214, 29139614, 4242
SHA = "0123456789abcdef0123456789abcdef01234567"
STACK = "infra/opentofu/live/l2-openstack-resources"
FILES = [f"{STACK}/quotas.tf", "docs/roadmap.md"]


def pull(author=OWNER, head_repo=1, base_repo=1, sha=SHA):
    return {"user": {"id": author}, "head": {"sha": sha, "repo": {"id": head_repo} if head_repo else None},
            "base": {"repo": {"id": base_repo}}}


def comment(body, author=OWNER, edited=False):
    created = "2026-12-09T10:00:00Z"
    return {"user": {"id": author}, "body": body, "created_at": created,
            "updated_at": "2026-12-09T10:05:00Z" if edited else created}


def decide(p, files=FILES, comments=()):
    return policy.decide(p, files, list(comments), STACK, OWNER, RENOVATE)


class Decide(unittest.TestCase):
    def test_owner_plans_by_itself(self):
        self.assertTrue(decide(pull())[0])

    def test_fork_never(self):
        self.assertEqual(decide(pull(head_repo=99)), (False, "from a fork"))
        self.assertEqual(decide(pull(head_repo=None)), (False, "from a fork"))

    def test_other_author_never(self):
        self.assertEqual(decide(pull(author=OTHER), comments=[comment(f"/plan {SHA}")]),
                         (False, "author not allowed"))

    def test_untouched_stack(self):
        self.assertEqual(decide(pull(), files=["README.md", "infra/opentofu/live/l2-openstack-resources-old/x.tf"]),
                         (False, "does not change the stack"))

    def test_bad_head_sha(self):
        self.assertEqual(decide(pull(sha="main")), (False, "no head commit"))

    def test_renovate_waits_without_plan(self):
        self.assertEqual(decide(pull(author=RENOVATE)), (False, policy.WAITING))

    def test_renovate_with_owner_plan(self):
        for body in (f"/plan {SHA}", f"  /plan {SHA}\n"):
            self.assertTrue(decide(pull(author=RENOVATE), comments=[comment(body)])[0], body)

    def test_renovate_plan_refused(self):
        cases = {
            "another user's": comment(f"/plan {SHA}", author=OTHER),
            "Renovate's own": comment(f"/plan {SHA}", author=RENOVATE),
            "edited": comment(f"/plan {SHA}", edited=True),
            "older commit": comment("/plan " + "f" * 40),
            "short prefix": comment(f"/plan {SHA[:7]}"),
            "longer than the SHA": comment(f"/plan {SHA}0"),
            "through an app": {**comment(f"/plan {SHA}"), "performed_via_github_app": {"id": 1}},
            "no sha": comment("/plan"),
            "text around": comment(f"please /plan {SHA}"),
            "upper case": comment(f"/plan {SHA.upper()}"),
            "other command": comment(f"/apply {SHA}"),
        }
        for name, item in cases.items():
            self.assertEqual(decide(pull(author=RENOVATE), comments=[item]), (False, policy.WAITING), name)



PLAN = "0123456789ab"


class MainCommands(unittest.TestCase):
    POSTED = "2026-12-09T09:00:00Z"

    def test_apply_and_plan(self):
        self.assertEqual(policy.main_command(comment(f"/apply {SHA} {PLAN}"), OWNER, self.POSTED), ("apply", SHA, PLAN))
        self.assertEqual(policy.main_command(comment(f" /plan {SHA}\n"), OWNER, self.POSTED), ("plan", SHA, None))

    def test_refused(self):
        cases = {
            "another user's": comment(f"/apply {SHA} {PLAN}", author=OTHER),
            "Renovate's": comment(f"/apply {SHA} {PLAN}", author=RENOVATE),
            "edited": comment(f"/apply {SHA} {PLAN}", edited=True),
            "through an app": {**comment(f"/apply {SHA} {PLAN}"), "performed_via_github_app": {"id": 1}},
            "without the plan": comment(f"/apply {SHA}"),
            "short plan": comment(f"/apply {SHA} {PLAN[:8]}"),
            "short prefix": comment(f"/apply {SHA[:12]} {PLAN}"),
            "text around": comment(f"ok /apply {SHA} {PLAN}"),
            "upper case": comment(f"/apply {SHA.upper()} {PLAN}"),
            "two commands": comment(f"/apply {SHA} {PLAN}\n/apply {SHA} {PLAN}"),
            "/plan with a plan": comment(f"/plan {SHA} {PLAN}"),
        }
        for name, item in cases.items():
            self.assertIsNone(policy.main_command(item, OWNER, self.POSTED), name)
        self.assertIsNone(policy.main_command(comment(f"/apply {SHA} {PLAN}"), OWNER, "2026-12-09T10:00:00Z"),
                          "not newer than the plan")

    def test_apply_refusal(self):
        other, digest = "f" * 40, PLAN + "9" * 52

        def refusal(sha=SHA, plan=PLAN, head=SHA, age=3600, digest_ok=True):
            return policy.apply_refusal(sha, plan, SHA, digest, head, age, digest_ok)

        self.assertIsNone(refusal())
        self.assertIn("another commit", refusal(sha=other))
        self.assertIn("another plan", refusal(plan="0" * 12))
        self.assertIn("moved", refusal(head=other))
        self.assertIn("24 hours", refusal(age=86400))
        self.assertIn("24 hours", refusal(age=-5))  # a clock gone back
        self.assertIn("changed", refusal(digest_ok=False))


if __name__ == "__main__":
    unittest.main()
