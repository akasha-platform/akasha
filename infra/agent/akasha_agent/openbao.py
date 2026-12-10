"""OpenBao: the agent's AppRole login and what its token may do (ADR-0070)."""

import base64
import time

from . import web


class OpenBaoError(Exception):
    pass


class OpenBao:
    """The agent's identity. Its own token (policy runner-agent) is kept in memory only and
    renewed by logging in again when too little of it is left for a job."""

    def __init__(self, address, approle_dir, min_left=1200):
        self.address = address.rstrip("/")
        self.approle_dir = approle_dir
        self.min_left = min_left  # seconds: a job's token dies with the agent's (ADR-0070)
        self._token = None
        self._expires = 0.0

    def _call(self, method, path, token=None, body=None):
        headers = {"X-Vault-Token": token} if token else {}
        return web.request(method, f"{self.address}/v1/{path}", headers, body)

    def _as_agent(self, method, path, body=None):
        """A call with the agent's token; on 403 (a token revoked or expired early) the agent
        logs in again once."""
        response = self._call(method, path, self.token(), body)
        if response.status == 403:
            self._token = None
            response = self._call(method, path, self.token(), body)
        return response

    def _read(self, name):
        with open(f"{self.approle_dir}/{name}", encoding="ascii") as file:
            return file.read().strip()

    def token(self):
        """The agent's token, logging in again when less than `min_left` seconds are left."""
        if self._token is None or self._expires - time.time() < self.min_left:
            response = self._call("POST", "auth/approle/login",
                                  body={"role_id": self._read("role-id"), "secret_id": self._read("secret-id")})
            if response.status != 200:
                raise OpenBaoError(f"AppRole login refused: HTTP {response.status}")
            auth = response.json()["auth"]
            self._token = auth["client_token"]
            self._expires = time.time() + auth["lease_duration"]
        return self._token

    def relogin(self):
        """Log in again now: a child token dies with the agent's, so an apply's token must come
        from a token with its whole hour ahead (ADR-0072)."""
        self._token = None
        return self.token()

    def child_token(self, role, uses=None, ttl=None, policies=None):
        """A token from a token role (tofu-pr, tofu-main): (token, accessor). `uses`, `ttl` and
        `policies` narrow it further: the agent's own read of the OpenStack credential takes a
        token of one use and a minute, since a job token cannot revoke itself (ADR-0070); a job
        of main gets tofu-main without its read of that credential."""
        body = {}
        if uses is not None:
            body["num_uses"] = uses
        if ttl is not None:
            body["ttl"] = ttl
        if policies is not None:
            body["policies"] = list(policies)
        response = self._as_agent("POST", f"auth/token/create/{role}", body)
        if response.status != 200:
            raise OpenBaoError(f"token role {role} refused: HTTP {response.status}")
        auth = response.json()["auth"]
        return auth["client_token"], auth["accessor"]

    def read_kv(self, path, token):
        response = self._call("GET", path, token)
        if response.status != 200:
            raise OpenBaoError(f"read of {path} refused: HTTP {response.status}")
        return response.json()["data"]["data"]

    def sign(self, key, data):
        """RSASSA-PKCS1-v1_5 over SHA-256 (RS256) with a Transit key; the raw signature."""
        response = self._as_agent("POST", f"transit/sign/{key}", {
            "input": base64.b64encode(data).decode(),
            "hash_algorithm": "sha2-256",
            "signature_algorithm": "pkcs1v15",
        })
        if response.status != 200:
            raise OpenBaoError(f"signing with {key} refused: HTTP {response.status}")
        return base64.b64decode(response.json()["data"]["signature"].split(":", 2)[2])
