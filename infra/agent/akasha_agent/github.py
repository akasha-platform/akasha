"""GitHub's REST API as the App akasha-ci-agent (ADR-0068): the JWT is signed by OpenBao
Transit, the installation token is narrowed to the repository and cached until close to expiry."""

import base64
import json
import time
from datetime import datetime
from urllib.parse import quote

from . import web

API_VERSION = "2022-11-28"
# What the agent's cycle needs: read pull requests, their files and comments, download a
# commit, write check runs; comments on a pull request's conversation need pull requests write
# (issues write is not enough there: HTTP 403, 2026-12-12), reactions need issues write
# (main's plan, /apply, ADR-0072).
PERMISSIONS = {"metadata": "read", "contents": "read", "pull_requests": "write", "issues": "write",
               "checks": "write"}
TARBALL_LIMIT = 50 * 1024 * 1024  # the repository's tarball is under 1 MiB (2026-12)


class GitHubError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def app_jwt(app_id, sign, now=None):
    """An RS256 JWT of the App, valid nine minutes (GitHub accepts at most ten), backdated a
    minute against clock skew. `sign` turns the signing input into the raw signature."""
    now = int(now if now is not None else time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64url(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(app_id)}).encode())
    signing_input = f"{header}.{claims}"
    return f"{signing_input}.{_b64url(sign(signing_input.encode()))}"


def why(response):
    """GitHub's reason for a refusal, for the journal: its message and the permissions the
    endpoint accepts (X-Accepted-GitHub-Permissions). Neither holds a secret."""
    parts = []
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        message = None
    if isinstance(message, str):
        parts.append(message[:200])
    accepted = response.headers.get("x-accepted-github-permissions")
    if accepted:
        parts.append(f"accepted permissions: {accepted[:200]}")
    return f" ({'; '.join(parts)})" if parts else ""


class GitHub:
    def __init__(self, api, app_id, installation_id, repository, sign):
        self.api = api.rstrip("/")
        self.app_id = app_id
        self.installation_id = installation_id
        self.repository = repository
        self.sign = sign
        self._token = None
        self._token_expires = 0.0
        self._etags = {}  # url -> (etag, cached JSON)

    def _headers(self, bearer):
        return {"Authorization": f"Bearer {bearer}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION, "User-Agent": "akasha-ci-agent"}

    def token(self):
        """The installation token, renewed when less than ten minutes are left."""
        if self._token is None or self._token_expires - time.time() < 600:
            jwt = app_jwt(self.app_id, self.sign)
            response = web.request("POST", f"{self.api}/app/installations/{self.installation_id}/access_tokens",
                                   self._headers(jwt), {"repositories": [self.repository.split("/", 1)[1]],
                                                        "permissions": PERMISSIONS})
            if response.status != 201:
                raise GitHubError(f"installation token refused: HTTP {response.status}{why(response)}")
            data = response.json()
            self._token = data["token"]
            self._token_expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00")).timestamp()
        return self._token

    def _call(self, method, path, body=None, conditional=False, limit=10 * 1024 * 1024):
        url = path if path.startswith("https://") else f"{self.api}{path}"
        headers = self._headers(self.token())
        if conditional and url in self._etags:
            headers["If-None-Match"] = self._etags[url][0]
        response = web.request(method, url, headers, body, limit=limit)
        if response.status == 401:  # the installation token was revoked or expired early
            self._token = None
            headers.update(self._headers(self.token()))
            response = web.request(method, url, headers, body, limit=limit)
        if conditional and response.status == 304:
            return self._etags[url][1]
        if response.status >= 400:
            raise GitHubError(f"{method} {url.split('?')[0]}: HTTP {response.status}{why(response)}", response.status)
        data = response.json() if response.body and response.headers.get("content-type", "").startswith(
            "application/json") else response.body
        if conditional and "etag" in response.headers:
            self._etags[url] = (response.headers["etag"], data)
        return data

    def _pages(self, path, limit=30):
        """Every page of a list (100 items per page, at most `limit` pages)."""
        items = []
        for page in range(1, limit + 1):
            separator = "&" if "?" in path else "?"
            chunk = self._call("GET", f"{path}{separator}per_page=100&page={page}")
            items.extend(chunk)
            if len(chunk) < 100:
                break
        return items

    def open_pulls(self):
        """Open pull requests; a conditional request, so that an unchanged list costs nothing."""
        return self._call("GET", f"/repos/{self.repository}/pulls?state=open&per_page=100", conditional=True)

    def pull_files(self, number):
        return [item["filename"] for item in self._pages(f"/repos/{self.repository}/pulls/{number}/files")]

    def comments(self, number):
        return self._pages(f"/repos/{self.repository}/issues/{number}/comments")

    def check_runs(self, sha, name):
        data = self._call("GET", f"/repos/{self.repository}/commits/{sha}/check-runs"
                                 f"?check_name={quote(name, safe='')}&app_id={self.app_id}&filter=all")
        return data.get("check_runs", [])

    def create_check(self, sha, name, title, summary):
        return self._call("POST", f"/repos/{self.repository}/check-runs", {
            "name": name, "head_sha": sha, "status": "in_progress",
            "output": {"title": title, "summary": summary}})["id"]

    def skip_check(self, sha, name, title, summary):
        """A completed check run "skipped": it satisfies a required check (ADR-0072)."""
        self._call("POST", f"/repos/{self.repository}/check-runs", {
            "name": name, "head_sha": sha, "status": "completed", "conclusion": "skipped",
            "output": {"title": title, "summary": summary}})

    def complete_check(self, check_id, conclusion, title, summary, text=None):
        output = {"title": title, "summary": summary[:65000]}
        if text:
            output["text"] = text[:65000]
        self._call("PATCH", f"/repos/{self.repository}/check-runs/{check_id}",
                   {"status": "completed", "conclusion": conclusion, "output": output})

    def branch_head(self, branch):
        """The commit at the head of a branch; a conditional request."""
        return self._call("GET", f"/repos/{self.repository}/branches/{quote(branch, safe='')}",
                          conditional=True)["commit"]["sha"]

    def merged_pull(self, sha):
        """The number of the pull request merged as commit `sha`, or None."""
        for item in self._call("GET", f"/repos/{self.repository}/commits/{sha}/pulls"):
            if item.get("merged_at") and item.get("merge_commit_sha") == sha:
                return item["number"]
        return None

    def add_comment(self, number, body):
        """A comment on a pull request's conversation; returns it (id, created_at)."""
        return self._call("POST", f"/repos/{self.repository}/issues/{number}/comments", {"body": body})

    def comment(self, comment_id):
        """One comment read again, or None when it was deleted."""
        try:
            return self._call("GET", f"/repos/{self.repository}/issues/comments/{comment_id}")
        except GitHubError as error:
            if error.status == 404:
                return None
            raise

    def react(self, comment_id, content):
        """A reaction on a comment: "eyes" (seen), "rocket" (applied), "-1" (refused or failed)."""
        self._call("POST", f"/repos/{self.repository}/issues/comments/{comment_id}/reactions", {"content": content})

    def tarball(self, sha):
        data = self._call("GET", f"/repos/{self.repository}/tarball/{sha}", limit=TARBALL_LIMIT)
        if not isinstance(data, bytes):
            raise GitHubError("the tarball is not an archive")
        return data
