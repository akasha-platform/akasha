"""Which pull requests get a plan (ADR-0071 and its Updates). Pure functions: no network.

* The pull request comes from this repository, never from a fork.
* The owner's pull requests plan by themselves.
* Renovate's plan only after the owner's comment `/plan <sha>`, never edited, whose SHA (at
  least 7 hex digits) is a prefix of the pull request's head: a new commit needs a new `/plan`.
* Anyone else's never.
* The pull request changes a file of the stack.
"""

import re

PLAN_COMMENT = re.compile(r"/plan ([0-9a-f]{7,40})")
WAITING = "Renovate's pull request waits for the owner's /plan <sha>"


def from_this_repository(pull):
    head, base = pull.get("head") or {}, pull.get("base") or {}
    head_repo, base_repo = head.get("repo") or {}, base.get("repo") or {}
    return bool(head_repo) and head_repo.get("id") is not None and head_repo.get("id") == base_repo.get("id")


def touches(files, stack_path):
    prefix = stack_path.rstrip("/") + "/"
    return any(name.startswith(prefix) for name in files)


def plan_approved(comments, head_sha, owner_id):
    """True when the owner commented `/plan <prefix of head_sha>` and never edited it."""
    for comment in comments:
        user = comment.get("user") or {}
        if user.get("id") != owner_id:
            continue
        if comment.get("created_at") != comment.get("updated_at"):
            continue  # edited: an approval must be read as it was written
        match = PLAN_COMMENT.fullmatch((comment.get("body") or "").strip())
        if match and head_sha.startswith(match.group(1)):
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
