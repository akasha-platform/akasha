"""Keystone: a token per job from tofu-l2's application credential, revoked when the job ends
(ADR-0071 Updates). The job gets the token only, never the credential."""

from . import web


class KeystoneError(Exception):
    pass


def issue_token(auth_url, credential_id, credential_secret):
    """A token scoped like the application credential (project admin), valid at most an hour
    (fernet_token_expiry 3600, step 3d-5b)."""
    response = web.request("POST", f"{auth_url.rstrip('/')}/auth/tokens", body={"auth": {"identity": {
        "methods": ["application_credential"],
        "application_credential": {"id": credential_id, "secret": credential_secret}}}})
    token = response.headers.get("x-subject-token")
    if response.status != 201 or not token:
        raise KeystoneError(f"token refused: HTTP {response.status}")
    return token


def revoke_token(auth_url, token):
    """Revoke the token with itself (policy identity:revoke_token allows the token's subject)."""
    response = web.request("DELETE", f"{auth_url.rstrip('/')}/auth/tokens",
                           {"X-Auth-Token": token, "X-Subject-Token": token})
    if response.status not in (204, 404):
        raise KeystoneError(f"revocation refused: HTTP {response.status}")
