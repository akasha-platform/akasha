"""A small HTTP client over urllib: JSON in and out, the status never raised as an exception.

Named `web` and not `http`, so that it never shadows the standard library's `http`.
"""

import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field

CONTEXT = ssl.create_default_context()  # the system store holds the lab's root CA (lab_trust)


class NetworkError(Exception):
    """The server could not be reached (DNS, TCP, TLS, timeout); the message names no secret."""


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)  # lower-case names
    body: bytes = b""

    def json(self):
        return json.loads(self.body) if self.body else {}


def request(method, url, headers=None, body=None, timeout=30):
    """Send one request. `body` is JSON-encoded unless it is bytes. Returns a Response."""
    headers = dict(headers or {})
    data = None
    if body is not None:
        if isinstance(body, bytes):
            data = body
        else:
            data = json.dumps(body).encode()
            headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CONTEXT) as response:
            return Response(response.status, _lower(response.headers), response.read())
    except urllib.error.HTTPError as error:
        return Response(error.code, _lower(error.headers), error.read())
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", None) or type(error).__name__
        raise NetworkError(f"{method} {url.split('?')[0]}: {reason}") from None


def _lower(headers):
    return {key.lower(): value for key, value in headers.items()} if headers else {}
