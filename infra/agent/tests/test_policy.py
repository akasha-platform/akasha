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


if __name__ == "__main__":
    unittest.main()
