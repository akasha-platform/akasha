"""A small HTTP client over urllib: JSON in and out, the status never raised as an exception.

Named `web` and not `http`, so that it never shadows the standard library's `http`.
"""

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

CONTEXT = ssl.create_default_context()  # the system store holds the lab's root CA (lab_trust)


class NetworkError(Exception):
    """The server could not be reached (DNS, TCP, TLS, timeout), or answered too much; the
    message names no secret."""


class Redirects(urllib.request.HTTPRedirectHandler):
    """Follow HTTPS redirects only, and send the Authorization header only to the same host
    (urllib copies every header to the new location)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new, old = urllib.parse.urlsplit(newurl), urllib.parse.urlsplit(req.full_url)
        if new.scheme != "https":
            return None  # the 3xx answer is returned as it is
        follow = super().redirect_request(req, fp, code, msg, headers, newurl)
        if follow is not None and new.hostname != old.hostname:
            follow.remove_header("Authorization")
        return follow


OPENER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CONTEXT), Redirects)


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)  # lower-case names
    body: bytes = b""

    def json(self):
        return json.loads(self.body) if self.body else {}


def request(method, url, headers=None, body=None, timeout=30, limit=10 * 1024 * 1024):
    """Send one request. `body` is JSON-encoded unless it is bytes. Returns a Response; an
    answer larger than `limit` bytes raises NetworkError."""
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
        with OPENER.open(req, timeout=timeout) as response:
            return Response(response.status, _lower(response.headers), _read(response, limit, method, url))
    except urllib.error.HTTPError as error:
        return Response(error.code, _lower(error.headers), _read(error, limit, method, url))
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", None) or type(error).__name__
        raise NetworkError(f"{method} {url.split('?')[0]}: {reason}") from None


def _read(response, limit, method, url):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise NetworkError(f"{method} {url.split('?')[0]}: answer larger than {limit} bytes")
    return data


def _lower(headers):
    return {key.lower(): value for key, value in headers.items()} if headers else {}
