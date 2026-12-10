"""Download a pinned VM base image to the laptop cache, check its SHA-512 and, with --upload,
publish it to Glance (ADR-0033, ADR-0072).

    uv run --locked python infra/opentofu/scripts/fetch_image.py debian13
    uv run --locked python infra/opentofu/scripts/fetch_image.py debian13 --upload

Reads infra/opentofu/live/l0-host/images.json, downloads the image (Debian redirects to a
mirror) into ~/.cache/akasha/images/ and keeps it only when size and SHA-512 match the pinned
values; a mismatch deletes the download and fails. An existing file is checked again instead of
being downloaded. L0 uploads the checked file to the host itself.

--upload then publishes the checked file to Glance as the user tofu-l2, whose application
credential the L2 session exports (OS_APPLICATION_CREDENTIAL_ID, OS_APPLICATION_CREDENTIAL_SECRET,
runbook opentofu-l2.md): an image named after the file (without .qcow2), visibility shared, in
the project admin. An image of that name that Glance holds with the pinned size and SHA-512 is
kept as it is; one that differs is never touched, the script stops. L2 looks the image up and
shares it with the project k8s.
"""

import argparse
import hashlib
import json
import os
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

INFRA = Path(__file__).resolve().parent.parent.parent
PINS = INFRA / "opentofu" / "live" / "l0-host" / "images.json"
CACHE = Path.home() / ".cache" / "akasha" / "images"
CHUNK = 1 << 20
# The same endpoint and CA as the L2 stack's provider (provider.tf).
AUTH_URL = "https://api.akasha.internal:5000/v3"
REGION = "RegionOne"
CACERT = INFRA / "pki" / "akasha-root-ca.crt"
TIMEOUT = 120
WAIT_ACTIVE = 300


def fail(message: str) -> None:
    print(f"fetch_image: {message}", file=sys.stderr)
    sys.exit(1)


def sha512_of(path: Path) -> str:
    digest = hashlib.sha512()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def check(path: Path, pin: dict) -> bool:
    return path.stat().st_size == pin["size"] and sha512_of(path) == pin["sha512"]


def fetch(pin: dict) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / pin["file"]
    if target.exists():
        if check(target, pin):
            print(f"ok: {target} matches the pinned SHA-512")
            return target
        fail(f"{target} exists but does NOT match the pin; delete it and run again")
    with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as partial:
        tmp = Path(partial.name)
    try:
        print(f"downloading {pin['url']} ({pin['size']} bytes)")
        # TLS is verified by default; a redirect to another URL (the mirror) is followed, which is
        # fine because integrity comes from the pinned SHA-512, not from the transport.
        received = 0
        with urllib.request.urlopen(pin["url"], timeout=60) as response, tmp.open("wb") as out:
            while chunk := response.read(CHUNK):
                received += len(chunk)
                if received > pin["size"]:
                    fail("the download is larger than the pinned size: stopped and deleted")
                out.write(chunk)
        if not check(tmp, pin):
            fail("size or SHA-512 does NOT match the pin: download deleted")
        os.replace(tmp, target)
        print(f"ok: {target} matches the pinned SHA-512")
        return target
    finally:
        tmp.unlink(missing_ok=True)


class Glance:
    """Keystone and Glance's public endpoints with a token of tofu-l2, revoked by close()."""

    def __init__(self) -> None:
        self.tls = ssl.create_default_context(cafile=CACERT)
        credential = {
            "id": os.environ.get("OS_APPLICATION_CREDENTIAL_ID", ""),
            "secret": os.environ.get("OS_APPLICATION_CREDENTIAL_SECRET", ""),
        }
        if not all(credential.values()):
            fail("--upload needs the credential of tofu-l2 in this shell (runbook opentofu-l2.md)")
        body = {"auth": {"identity": {"methods": ["application_credential"],
                                      "application_credential": credential}}}
        with self.call("POST", f"{AUTH_URL}/auth/tokens", body) as response:
            self.token = response.headers["X-Subject-Token"]
            catalog = json.load(response)["token"]["catalog"]
        urls = [e["url"] for s in catalog if s["type"] == "image" for e in s["endpoints"]
                if e["interface"] == "public" and e["region_id"] == REGION]
        if len(urls) != 1:
            self.close()
            fail(f"expected one public image endpoint in {REGION}, found {len(urls)}")
        self.url = urls[0].rstrip("/")

    def call(self, method: str, url: str, body=None, data=None, headers=None):
        headers = dict(headers or {})
        if getattr(self, "token", None):
            headers["X-Auth-Token"] = self.token
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        return urllib.request.urlopen(request, timeout=TIMEOUT, context=self.tls)

    def json(self, method: str, path: str, body=None):
        with self.call(method, self.url + path, body) as response:
            return json.loads(response.read() or b"null")

    def close(self) -> None:
        # Revoke the token: it would otherwise stay valid for its whole lifetime.
        self.call("DELETE", f"{AUTH_URL}/auth/tokens",
                  headers={"X-Subject-Token": self.token}).close()


def matches(image: dict, pin: dict) -> bool:
    return (image["status"] == "active" and image.get("size") == pin["size"]
            and image.get("os_hash_algo") == "sha512"
            and image.get("os_hash_value") == pin["sha512"])


def upload(glance: Glance, pin: dict, path: Path) -> None:
    name = pin["file"].removesuffix(".qcow2")
    query = urllib.parse.urlencode({"name": name})
    found = glance.json("GET", f"/v2/images?{query}")["images"]
    if len(found) > 1:
        fail(f"{len(found)} images named {name} ({', '.join(i['id'] for i in found)}): keep one")
    if found:
        image = found[0]
        if matches(image, pin):
            print(f"ok: {name} ({image['id']}) is in Glance with the pinned SHA-512")
            return
        fail(f"{name} ({image['id']}) is in Glance, status {image['status']}, but does NOT match"
             " the pin: check it and delete it, then run again")
    image = glance.json("POST", "/v2/images", {
        "name": name, "container_format": "bare", "disk_format": "qcow2",
        "visibility": "shared", **pin.get("properties", {})})
    print(f"created {name} ({image['id']}), uploading {pin['size']} bytes")
    try:
        with path.open("rb") as data:
            glance.call("PUT", f"{glance.url}/v2/images/{image['id']}/file", data=data, headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(pin["size"])}).close()
        deadline = time.monotonic() + WAIT_ACTIVE
        while (image := glance.json("GET", f"/v2/images/{image['id']}"))["status"] in (
                "queued", "saving", "importing") and time.monotonic() < deadline:
            time.sleep(5)
        if not matches(image, pin):
            raise RuntimeError(f"Glance holds status {image['status']}, size {image.get('size')},"
                               f" {image.get('os_hash_algo')} {image.get('os_hash_value')}")
    except Exception as error:
        # The image is this run's own and incomplete or wrong: delete it so that a new run starts
        # clean (a file that reached Glance whole is uploaded again, 342 MB).
        try:
            glance.call("DELETE", f"{glance.url}/v2/images/{image['id']}").close()
        except urllib.error.URLError as cleanup:
            fail(f"upload failed ({error}); deleting image {image['id']} failed too ({cleanup}):"
                 " delete it, then run again")
        fail(f"upload failed, image {image['id']} deleted: {error}")
    print(f"ok: {name} ({image['id']}) uploaded, Glance's SHA-512 matches the pin")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("image", help="an image of images.json")
    parser.add_argument("--upload", action="store_true", help="publish it to Glance as tofu-l2")
    args = parser.parse_args()
    pins = json.loads(PINS.read_text())
    pin = pins.get(args.image)
    if pin is None:
        fail(f"unknown image '{args.image}'; known: {', '.join(sorted(pins))}")
    if not pin["url"].startswith("https://"):
        fail("only https:// URLs are accepted")
    path = fetch(pin)
    if not args.upload:
        return
    try:
        glance = Glance()
    except urllib.error.HTTPError as error:
        fail(f"Keystone refused the credential of tofu-l2: HTTP {error.code}")
    try:
        upload(glance, pin, path)
    except urllib.error.HTTPError as error:
        fail(f"{error.url}: HTTP {error.code} {error.read(500).decode(errors='replace')}")
    finally:
        glance.close()


if __name__ == "__main__":
    main()
