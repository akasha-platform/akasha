"""Which pull requests get a plan (ADR-0071 and its Updates). Pure functions: no network.

* The pull request comes from this repository, never from a fork.
* The owner's pull requests plan by themselves.
* Renovate's plan only after the owner's own comment `/plan <sha>` with the head commit's full
  SHA (a short prefix could be matched by a crafted commit), never edited, not posted through an
  app acting for the owner: a new commit needs a new `/plan`.
* Anyone else's never.
* The pull request changes a file of the stack.

main's plan is applied on the owner's own `/apply <sha> <plan>` on the merged pull request,
written after the plan's comment, for the planned commit and plan file, still main's head,
within 24 hours (ADR-0072).
"""

import re
from datetime import datetime

PLAN_COMMENT = re.compile(r"/plan ([0-9a-f]{40})")
# `/apply <sha> <plan>`: <plan> is the first 12 hex of the kept plan file's SHA-256, so that an
# approval names the plan the owner read, not only its commit (a commit may be planned again).
MAIN_COMMAND = re.compile(r"/apply ([0-9a-f]{40}) ([0-9a-f]{12})|/plan ([0-9a-f]{40})")
PLAN_ID = 12
PLAN_MAX_AGE = 86400  # seconds: an older plan of main is not applied (ADR-0072)
WAITING = "Renovate's pull request waits for the owner's /plan <sha>"


def from_this_repository(pull):
    head, base = pull.get("head") or {}, pull.get("base") or {}
    head_repo, base_repo = head.get("repo") or {}, base.get("repo") or {}
    return bool(head_repo) and head_repo.get("id") is not None and head_repo.get("id") == base_repo.get("id")


def touches(files, stack_path):
    prefix = stack_path.rstrip("/") + "/"
    return any(name.startswith(prefix) for name in files)


def owners_own(comment, owner_id):
    """The owner wrote it, never edited it, and not through an app acting for them."""
    user = comment.get("user") or {}
    return (user.get("id") == owner_id and comment.get("created_at") == comment.get("updated_at")
            and not comment.get("performed_via_github_app"))


def plan_approved(comments, head_sha, owner_id):
    """True when the owner commented `/plan <head_sha>` and never edited it."""
    for comment in comments:
        if not owners_own(comment, owner_id):
            continue  # an approval must be the owner's, read as it was written
        match = PLAN_COMMENT.fullmatch((comment.get("body") or "").strip())
        if match and match.group(1) == head_sha:
            return True
    return False


def decide(pull, files, comments, stack_path, owner_id, renovate_id):
    """(True, reason) when the pull request's head commit gets a plan of the stack."""
    head_sha = (pull.get("head") or {}).get("sha") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        return False, "no head commit"
    if not from_this_repository(pull):
        return False, "from a fork"
    if not touches(files, stack_path):
        return False, "does not change the stack"
    author = (pull.get("user") or {}).get("id")
    if author == owner_id:
        return True, "the owner's pull request"
    if author == renovate_id:
        if plan_approved(comments, head_sha, owner_id):
            return True, "Renovate's pull request, /plan by the owner"
        return False, WAITING
    return False, "author not allowed"


# --- main's plan (ADR-0072) -------------------------------------------------------------------


def timestamp(text):
    """GitHub's ISO 8601 time ("2026-12-10T12:00:00Z") in seconds."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def main_command(comment, owner_id, plan_posted):
    """("apply", sha, plan) or ("plan", sha, None) for the owner's own `/apply <sha> <plan>` or
    `/plan <sha>` written after the plan's comment (`plan_posted`, GitHub's time), else None."""
    if not owners_own(comment, owner_id):
        return None
    if timestamp(comment.get("created_at") or "1970-01-01T00:00:00Z") <= timestamp(plan_posted):
        return None
    match = MAIN_COMMAND.fullmatch((comment.get("body") or "").strip())
    if match is None:
        return None
    return ("apply", match.group(1), match.group(2)) if match.group(1) else ("plan", match.group(3), None)


def apply_refusal(sha, plan_id, planned_sha, planned_digest, head_sha, age, digest_ok):
    """Why `/apply <sha> <plan>` is refused, or None."""
    if sha != planned_sha:
        return "it names another commit than the plan's"
    if plan_id != planned_digest[:PLAN_ID]:
        return "it names another plan than the latest one: read the latest plan's comment"
    if head_sha != planned_sha:
        return "main has moved since the plan"
    if not 0 <= age < PLAN_MAX_AGE:
        return "the plan is older than 24 hours"
    if not digest_ok:
        return "the plan file changed on the runner"
    return None
