---
status: accepted
date: 2026-12-09
decision-makers: dhuy21
---

# The runner's identities: an OpenBao AppRole with token roles, and IAM Roles Anywhere

## Context and Problem Statement

The CI agent of ADR-0068 runs on the VM `runner` (ADR-0069, `10.10.0.13`). It needs:
* OpenBao: decrypt and write the L2 state (`tofu-l2-state`, ADR-0067), read `tofu-l2`'s
  OpenStack credential (`kv/openstack/tofu-l2`, for plans and applies of `main` only), and sign
  the GitHub App's JWT with a key imported into Transit (ADR-0068);
* AWS: read and write the L2 state and its lock in the bucket of ADR-0067.

Pull-request code runs during `plan` (ADR-0068): whatever a job holds, it may leak. The owner
bootstraps the identities by hand from the laptop. How does the runner authenticate to each?

Facts checked on 2026-12-09 (two independent research passes, OpenBao v2.7.3 source):
* AppRole checks `secret_id_bound_cidrs` against the client's address at login and copies
  `token_bound_cidrs` onto its tokens; a secret ID with `secret_id_ttl=0` and
  `secret_id_num_uses=0` never expires. A response-wrapped secret ID unwraps once: an
  interception shows as a failed unwrap. A token role's `allowed_policies` bounds the
  policies of the tokens created through it, fixes their maximum TTL and bound CIDRs, and can
  drop `default`; revoking a parent token revokes its children. VERIFIED:
  https://openbao.org/docs/api/auth/approle/, https://openbao.org/docs/concepts/response-wrapping/,
  https://openbao.org/docs/api/auth/token/, `internal/builtin/credential/approle/path_login.go`.
* The `cert` method would avoid any secret crossing at bootstrap and puts the certificate's
  serial in every audit line, but needs a client PKI role, a CRL and self-renewal, and a
  certificate that expires during a long shutdown. Root on the runner defeats both methods
  alike. VERIFIED: https://openbao.org/docs/auth/cert/.
* AWS advises temporary credentials for workloads, and IAM Roles Anywhere for workloads outside
  AWS. Roles Anywhere trusts a private CA given as a PEM bundle (CA:true, keyCertSign), needs
  end-entity certificates with digitalSignature, not CA, signed with SHA-256 or stronger, RSA
  or ECDSA; it costs nothing without AWS Private CA; sessions last 15 minutes to 12 hours,
  independent of the certificate's expiry; it checks no CRL by itself, only imported ones; the
  role's trust policy can match `aws:PrincipalTag/x509Subject/CN` and `x509Issuer/CN`. The
  `aws_signing_helper` serves as a `credential_process`, which the AWS SDK for Go v2 in
  OpenTofu 1.13 runs again when the credentials expire. VERIFIED:
  https://docs.aws.amazon.com/IAM/latest/UserGuide/best-practices.html,
  https://docs.aws.amazon.com/rolesanywhere/latest/userguide/trust-model.html,
  https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html,
  https://docs.aws.amazon.com/rolesanywhere/latest/userguide/authentication-create-session.html.
* AWS's web identity federation needs the issuer's discovery document and keys on a public
  HTTPS URL: not possible with OpenBao inside the lab. OpenBao's AWS secrets engine is an
  external plugin that holds a long-lived AWS key. VERIFIED:
  https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html,
  https://github.com/openbao/openbao-plugins.
* The lab's intermediate CA (`pki`, ADR-0046) has an EC P-384 key; its only role, `server`,
  issues names under `akasha.internal` with `enforce_hostnames`, server use only.

## Decision Drivers

* No long-lived cloud credential anywhere; nothing in GitHub (ADR-0068).
* A pull request's job holds less than the agent, for less time, from the runner's address only.
* One person can bootstrap, rotate and revoke it with the lab's existing pieces.

## Considered Options

* OpenBao: **an AppRole with token roles**; the `cert` method; a JWT signed by a key on the
  runner.
* AWS: **IAM Roles Anywhere**; an IAM user's access key; OpenBao's AWS secrets plugin; web
  identity federation (not possible).
* Roles Anywhere's CA: **the existing intermediate with a dedicated client role**; a new
  intermediate for AWS only, signed by the offline root.

## Decision Outcome

Chosen by the owner on 2026-12-09.

* **OpenBao: the AppRole `runner`** on the mount `approle` (ADR-0049):
  * `secret_id_bound_cidrs` and `token_bound_cidrs` `10.10.0.13/32`; the secret ID does not
    expire (`secret_id_ttl=0`, `secret_id_num_uses=0`) and carries its bootstrap date as
    metadata; the agent's token lasts 1 hour, renewable up to 24 hours, then the agent logs in
    again;
  * **bootstrap**: the owner creates the secret ID on the laptop with a 5-minute wrap and
    pipes the wrapping token over SSH to the runner, which unwraps it and keeps the secret ID
    in a root-only file that the jobs' sandbox cannot read. Replacing it: a new secret ID,
    then the old one destroyed;
  * the agent's policy allows only creating job tokens through two token roles, signing with
    the GitHub App's key (step 3d-4d) and issuing its AWS certificate (below);
  * **job tokens**, children of the agent's token, without `default`, bound to
    `10.10.0.13/32`, not renewable:
    * `tofu-pr`: `tofu-l2-state` only, at most 15 minutes, for pull-request plans;
    * `tofu-main`: `tofu-l2-state` and the read of `kv/openstack/tofu-l2`, at most 1 hour,
      for the plans, applies and drift plans of `main`;
  * `core`'s TLS listener opens to `10.10.0.13` (its host firewall). As ADR-0047 accepted for
    every new source, the runner could lock the admin out for 15 minutes with wrong passwords;
    the admin stays reachable through loopback.
* **AWS: IAM Roles Anywhere**:
  * a trust anchor holding the lab's intermediate certificate (not the root: a new
    intermediate would not be trusted by default); its second slot is kept for a rollover;
  * a PKI role `aws-runner` on `pki`: the single name `akasha-runner-aws` (which `server`
    cannot issue), client use only, EC P-256, 24 hours at most, no IP or other names;
  * an IAM role whose trust policy requires the trust anchor's ARN, `x509Subject/CN =
    akasha-runner-aws` and `x509Issuer/CN = akasha Intermediate CA`, with sessions of 1 hour
    and a policy on the state's bucket only (the keys of L2 and L3 and their locks, as
    `akasha-ci-state`);
  * the runner generates its key, has its certificate issued with its OpenBao token, renews
    it daily, and runs `aws_signing_helper` as OpenTofu's `credential_process`. Revoking the
    AppRole's secret ID ends AWS access within a day; disabling the profile or the trust
    anchor ends it at once.
* The steps: 3d-4b OpenBao (AppRole, token roles, policies, `core`'s firewall, the
  bootstrap); 3d-4c AWS (PKI role, trust anchor, profile, role, helper); 3d-4d the GitHub App
  and its key's import into Transit, by the owner.

### Consequences

* Good, because no AWS key and no OpenBao token lives long: the only standing secret is the
  secret ID, usable from the runner's address only.
* Good, because a pull request's plan can leak at most a 15-minute token that decrypts the L2
  state from the runner's address, which holds no secret (ADR-0066).
* Good, because every piece is the lab's own (AppRole, PKI, Transit) or AWS's free
  recommended path.
* Bad, because root on the runner yields the secret ID: GitHub App signatures, `tofu-main`
  tokens (OpenStack admin) and AWS sessions, until the owner destroys it. Nothing alerts on
  OpenBao's audit log yet (open question B25).
* Bad, because the secret ID crosses once, wrapped; the `cert` method would avoid it.
* Bad, because a missed certificate renewal fails closed, possibly in the middle of an apply
  (the lock then stays in S3).
* Bad, because the intermediate CA serves both the lab's servers and AWS: whoever can issue
  `akasha-runner-aws` from `pki` (the admin, and the runner's token) can reach the bucket.

### Confirmation

* The secret ID is refused from another address; a job token is refused from another address,
  after its TTL, and for any path outside its policies; `tofu-pr` cannot read
  `kv/openstack/tofu-l2`; revoking the agent's token revokes the job tokens.
* AWS refuses a session for a certificate with another CN, one from another CA, and an
  expired one; the role can reach no other object or bucket; the helper renews the session
  during a run longer than an hour.

## More Information

Related: ADR-0046, ADR-0047, ADR-0049, ADR-0066, ADR-0067, ADR-0068, ADR-0069. Research of
2026-12-09: the sources above, the OpenBao v2.7.3 source (AppRole, cert, token, audit), and
the AWS SDK for Go v2's process credentials provider.

## Updates

* 2026-12-09 (P3 step 3d-4b, independent review of the code): limits of the design, kept:
  * a job token cannot be cut short: it has no `default` policy, so it cannot revoke itself,
    and the agent has no `revoke-accessor`; only revoking the agent's token (every job with
    it) ends it before its TTL;
  * the job tokens die with the agent's token, at its 24-hour maximum: the agent must log in
    again before a `tofu-main` job when less than an hour is left (step 3d-5), or an apply
    stops halfway with its lock in S3;
  * the address binding trusts source addresses on `br-mgmt`: root on another VM there could
    take `10.10.0.13` and use a leaked token (closed by ADR-0073);
  * OpenBao's lockout also covers AppRole, by role ID: whoever knows the role ID and reaches
    port 8200 (the bastion, the runner) can lock the agent out for 15 minutes with wrong
    secret IDs (a denial of service only).
* 2026-12-09 (P3 step 3d-4b done, runbook [runner.md](../runbooks/runner.md)):
  * the `openbao` stack added the policies `runner-agent` and `tofu-l2-openstack-read`, the
    token roles `tofu-pr` and `tofu-main` and the AppRole `runner` (5 added; the next plan was
    empty); `core`'s port 8200 accepts `10.10.0.13`: the runner reaches `sys/health` over TLS
    (200), os-ctl01 still cannot connect, the bastion still can;
  * the secret ID went to the runner wrapped and was unwrapped there; it is the role's only
    secret ID;
  * `akasha-runner-approle check` passed its 17 checks: the agent's token (policies `default`
    and `runner-agent`, 1 hour, bound to `10.10.0.13`); `tofu-pr` (900 s, `tofu-l2-state`
    only, decrypts with `tofu-l2`, cannot read the OpenStack credential) and `tofu-main` (3600
    s, reads it, cannot use `tofu-l3` nor Kolla's passwords), both without `default` and not
    renewable; the agent itself cannot decrypt, read the credential or create other tokens;
    both job tokens die with the agent's token;
  * read from the laptop by accessor: both job tokens bound to `10.10.0.13`, not renewable,
    not orphans; revoking the agent's token removed them. Their `explicit_max_ttl` reads 0: the
    role's maximum caps the TTL at creation and is not stored on the token (OpenBao
    `token_store.go`);
  * a second secret ID of the role, used from another address (the laptop through the
    tunnel), was refused ("unauthorized by CIDR restrictions on the role"), then destroyed.
* 2026-12-09 (P3 step 3d-4c, decided by the owner before the code): three precisions on AWS.
  * **Only the agent holds the certificate's key.** Above, the runner ran
    `aws_signing_helper` as OpenTofu's `credential_process`: OpenTofu runs inside the job, and
    a pull request's code could then read the key and get AWS sessions from anywhere for a day
    (Roles Anywhere does not bind a certificate to an address). Instead, the agent exchanges
    the certificate for temporary credentials before each job and passes them to it, as it
    does with the OpenBao job token.
  * **Two profiles, each with its own role** (AWS refuses a role in two profiles: "Provided
    role ARNs should be unique across all Profiles", seen at the first try):
    `akasha-runner-pr`, 15 minutes, role `akasha-runner-state-pr`, which may only list the
    bucket and read the two states (a pull request's plan runs with `-lock=false`);
    `akasha-runner-main`, 1 hour, role `akasha-runner-state`, which may read and write the
    states and their locks. Both roles have the same trust policy.
  * **The AWS pieces are created by a runbook of `aws` commands** as `akasha-admin`
    ([aws-runner.md](../runbooks/aws-runner.md)), as the bucket and its policy were; their
    ARNs live in a private file.
  * The PKI role `aws-runner` issues the name `akasha-runner-aws` only, outside
    `akasha.internal` so that the role `server` cannot issue it, with `not_after_bound =
    forbid`: with OpenBao's default, a caller may choose its certificate's expiry and bypass
    `max_ttl` (an independent review found it in `cert_util.go`), which would have broken "AWS
    access ends within a day". Each renewal asks for no SAN (`exclude_cn_from_sans`, a
    parameter of the request, not of the role): the intermediate has no name constraints, the
    root does (ADR-0044). The certificate lasts a day, is renewed every 6 hours and retried
    every 5 minutes after a failure.
  * **Incident during the first check (2026-12-09 11:14 UTC): a test overwrote the L2
    state.** The check meant to prove main's write right with a PUT that S3 refuses before
    writing (`If-Match` on a wrong ETag). The header went through curl's configuration with
    unescaped quotes; curl dropped it (reproduced locally: the server received no `If-Match`),
    and the PUT replaced `l2/terraform.tfstate` with a 23-byte test string. No `tofu` ran
    meanwhile, and the next run would have failed to decrypt it (fail-closed). The state was
    restored as `akasha-admin` by copying its previous version (29 409 bytes, 2026-12-08
    10:37 UTC) over it; its SHA-256 matches the off-AWS copy of that time. The bucket's
    versioning (ADR-0067) made it a copy, not a rebuild. The check now passes headers as `-H`
    arguments, refuses any unconditional PUT on a state, and never writes a state: main's
    write right is read in its IAM policy instead.
  * **Step 3d-4c done** (runbook [aws-runner.md](../runbooks/aws-runner.md)): the `openbao`
    stack added the PKI role `aws-runner` (read back: the single name, `not_after_bound
    forbid`, client only, one day, EC P-256, not stored) and the path in `runner-agent`; AWS
    holds the trust anchor `akasha-lab-intermediate`, the roles and the two profiles; the
    runner renewed its first certificate (no SAN, key 600 root) and the timer runs every 6
    hours. `akasha-runner-aws-check` passed its 19 checks: both sessions obtained (899 and
    3599 s), both list and read the L2 state; the pull-request profile cannot write the state,
    take or release the lock, and a one-hour request is cut to 15 minutes; main takes and
    releases the lock and cannot write another key; AWS refuses a self-signed certificate
    named `akasha-runner-aws` ("Untrusted certificate") and a five-minute server certificate
    of the lab's CA (`aws-test.akasha.internal`, "Unable to assume role"); OpenBao refuses
    another name and a chosen expiry (400). An expired certificate was not tried: OpenBao
    issues none, and a self-signed one is refused earlier.
  * Roles Anywhere asks for no client-use extension: a server certificate of the lab's CA
    reaches the trust anchor too, and the trust policy's name condition is the barrier. The
    check sends AWS such a certificate (five minutes, issued by the admin) and expects a
    refusal. The `server` role, like `aws-runner` before this fix, lets its caller choose an
    expiry; only the admin can use it.
* 2026-12-14 (after P3, owner's choice, open question B26): **the jobs' OpenBao tokens are
  revoked when their job ends**, as HCP Terraform revokes its Vault token at the end of a run
  (its policy grants `auth/token/revoke-self`). A new policy `token-revoke-self` (that path
  only) joins both token roles, since their tokens have no `default` policy; after the job's
  unit stops, the agent revokes the job's token with the token itself, as it does its Keystone
  token, also when the job fails before it starts. The agent's own earlier token, replaced by a
  new login while still valid (one refused with 403 is dropped), is revoked with itself at the
  start of the next cycle: never during a job, since a token's revocation takes its children.
  A failed revocation is logged and the token left to expire, as are the tokens of an agent
  killed during a job. The AWS sessions keep their
  expiry (15 minutes, one hour) as their only bound: AWS revokes no single session, only
  every session of a role issued before a time, which would give the agent
  `iam:PutRolePolicy`. Options: the revocation with the token itself; the agent revoking by
  accessor (`auth/token/revoke-accessor`, which reaches any token whose accessor is known);
  the expiry alone. The policy is applied (stack `openbao`) before the agent that asks for it
  is deployed, else OpenBao refuses the tokens of `main`'s jobs.
* 2026-12-15 (B26 on the lab, #210 at `26bd908`): the stack `openbao` was applied first (1
  added, 2 changed; the state shows `token-revoke-self` in the allowed policies of both
  roles), then the agent was deployed (a second run changed nothing). OpenBao's audit log on
  `core` shows the revocations, each request answered without error:
  * the job tokens (policies `tofu-l2-state`, `token-revoke-self`) at 10:44:41 UTC, the
    second the check run of main's plan completed ("No changes."), and at 10:44:47, after
    the catch-up drift plan ("none");
  * the agent's earlier tokens (`default`, `runner-agent`) about every 51 minutes, at the
    start of the cycle after a new login;
  * the journal shows no failed revocation since the restart. The revocations of the
    runner's AWS certificate timer (every 6 hours, same policies) predate B26.
