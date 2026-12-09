"""AWS: a session of the read-only pull-request profile through IAM Roles Anywhere, and the S3
address ranges a job may reach (ADR-0070, ADR-0071)."""

import ipaddress
import json
import subprocess

from . import web

HELPER = "/usr/local/bin/aws_signing_helper"
IP_RANGES = "https://ip-ranges.amazonaws.com/ip-ranges.json"


class AwsError(Exception):
    pass


def session(config_path, key_dir, profile, seconds):
    """Temporary credentials (AccessKeyId, SecretAccessKey, SessionToken, Expiration) of a
    profile: "pr" (read-only, 15 minutes) or "main". The certificate's key stays with root."""
    with open(config_path, encoding="ascii") as file:
        config = json.load(file)
    result = subprocess.run(
        [HELPER, "credential-process",
         "--certificate", f"{key_dir}/current/cert.pem", "--private-key", f"{key_dir}/current/key.pem",
         "--trust-anchor-arn", config["trust_anchor_arn"], "--profile-arn", config[f"profile_{profile}_arn"],
         "--role-arn", config[f"role_{profile}_arn"], "--region", config["region"],
         "--session-duration", str(seconds)],
        capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise AwsError("Roles Anywhere refused the session")  # stderr may name the account
    return json.loads(result.stdout)


def s3_ranges(region, document=None):
    """The IPv4 ranges of S3 in `region`, from AWS's published ip-ranges.json."""
    if document is None:
        response = web.request("GET", IP_RANGES)
        if response.status != 200:
            raise AwsError(f"ip-ranges.json: HTTP {response.status}")
        document = response.json()
    ranges = {
        str(ipaddress.ip_network(prefix["ip_prefix"]))
        for prefix in document.get("prefixes", [])
        if prefix.get("service") == "S3" and prefix.get("region") == region
    }
    if not ranges:
        raise AwsError(f"no S3 range for {region}")
    return sorted(ranges)
