---
status: accepted
date: 2026-12-09
decision-makers: dhuy21
---

# The CI agent's pull-request plans: a standard-library Python service with sandboxed jobs

## Context and Problem Statement

ADR-0068 chose a pull-based agent on the VM `runner`; ADR-0069 sized the VM (512 MiB);
ADR-0070 gave it its identities (an OpenBao AppRole with the job token roles `tofu-pr` and
`tofu-main`, AWS sessions through IAM Roles Anywhere with a read-only profile for pull requests,
the GitHub App `akasha-ci-agent` whose key signs from Transit). Step 3d-5 writes the agent for
the plans of pull requests; the plans and applies of `main`, the nightly drift plan and the
ruleset come with step 3d-6. How is the agent built, and what does a pull request's job may
reach?

Facts checked on 2026-12-09:
* A `plan` runs the pull request's code (ADR-0068). Experiment 3d-1: `tofu plan
  -refresh=false` with no OpenStack credential works for L2 except its two
  `openstack_identity_role_v3` data sources, because the provider authenticates when first
  called.
* systemd can run a command as a transient unit (`systemd-run`) with `DynamicUser`,
  `ProtectSystem=strict`, private `/tmp`, `MemoryMax=`, `RuntimeMaxSec=`, and per-unit
  `IPAddressAllow=`/`IPAddressDeny=` enforced by cgroup BPF. VERIFIED:
  https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html,
  https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html.
* AWS publishes the address ranges of S3 per region in `ip-ranges.json`. VERIFIED:
  https://docs.aws.amazon.com/vpc/latest/userguide/aws-ip-ranges.html. Those ranges serve every
  account's buckets.
* GitHub: `GET /repos/{owner}/{repo}/tarball/{ref}` returns one commit's tree; a check run can
  be listed per commit filtered by name and App (`app_id`); a conditional request answered 304
  does not count against the rate limit. VERIFIED: https://docs.github.com/en/rest/repos/contents,
  https://docs.github.com/en/rest/checks/runs,
  https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api.
* The numeric IDs of the authors whose pull requests get a plan: the owner `dhuy21` 180307214,
  `renovate[bot]` 29139614 (GitHub API).

## Decision Drivers

* Code that is not on `main` holds nothing that matters beyond its own job (ADR-0068).
* Nothing new to trust on the machine that holds the keys: no third-party package, no git.
* One person can run, repair and read it; a crash or a restart loses nothing.
* 512 MiB of memory for the VM.

## Considered Options

* Language: **Python's standard library**, as the runner's helpers; Python with libraries
  (`httpx`, `hvac`) installed by uv.
* The pull request's code: **the tarball of its head commit through the API**; a git clone.
* The job's network: **an allow-list of addresses**; a proxy filtering by host name; no limit.
* The agent's progress: **its own check runs on GitHub**; a local file or database.
* A dead agent: **a heartbeat to healthchecks.io**; only the nightly drift plan.

## Decision Outcome

Chosen by the owner on 2026-12-09, each option in bold above.

* **The agent** is one Python program using only the standard library, run by a systemd
  service as root on the runner (root holds the AppRole's secret ID and the AWS key, ADR-0070).
  Every 60 seconds it lists the open pull requests with a conditional request.
* **Which pull requests get a plan**: open, from this repository (head and base repository are
  the same, so never a fork), opened by 180307214 or 29139614, whose changed files touch
  `infra/opentofu/live/l2-openstack-resources/`. Each new head commit gets one plan.
* **Progress lives on GitHub**: a commit that already has a check run `tofu-plan · l2` from the
  App is skipped. The agent keeps no state on disk; a restart or a rebuilt runner resumes.
* **One job at a time.** For a commit to plan, the agent:
  1. creates the check run `tofu-plan · l2` (in progress);
  2. downloads the commit's tarball into a fresh directory and refuses links and paths that
     leave it;
  3. creates a `tofu-pr` token (15 minutes) and a `runner-pr` AWS session (15 minutes,
     read-only), which it passes to the job as environment variables; the job never reads
     `/etc/akasha`;
  4. runs `tofu init` and `tofu plan -refresh=false -lock=false` with no OpenStack credential,
     providers only from the runner's mirror (`provider_installation` without `direct`), in a
     transient unit: `DynamicUser`, `ProtectSystem=strict`, `ProtectHome`, private `/tmp`,
     `ProtectProc=invisible`, `NoNewPrivileges`, `MemoryMax=300M`, `RuntimeMaxSec=15min`, and
     `IPAddressDeny=any` with `IPAddressAllow=` the router's DNS (`10.10.0.1`), OpenBao on
     `core` (`10.10.0.12`) and the S3 ranges of `eu-west-3` (refreshed from `ip-ranges.json` by
     Ansible);
  5. completes the check run with a summary only (counts and resource addresses; the
     repository is public) and keeps the full plan in a root-only directory of the runner.
* **The heartbeat**: after each successful cycle the agent pings a healthchecks.io check
  `akasha-runner-agent` (period 5 minutes, grace 10, the Discord integration of ADR-0060); a
  failed cycle pings `/fail` with the reason.
* **The steps**: 3d-5b the L2 stack plans without credentials (role IDs as committed values,
  checked by a `check` block); 3d-5c `tofu` and the provider mirror on the runner; 3d-5d the
  agent's code and tests; 3d-5e deployment and the Confirmation below.

### Consequences

* Good, because a pull request's code meets a 15-minute read-only identity, no OpenStack
  credential and a three-destination network.
* Good, because the agent adds no package to trust and no state to lose.
* Good, because a stalled agent is noticed within about 15 minutes.
* Bad, because the S3 ranges serve every bucket: code in a plan can still send what it holds to
  a bucket of its author in `eu-west-3`, or through DNS queries. It holds the L2 state (no
  secret, ADR-0066), a `tofu-pr` token usable from the runner's address only, and read-only AWS
  credentials for 15 minutes.
* Bad, because the agent is custom code with root's keys: its tests and the Confirmation carry
  that risk (ADR-0068).
* Bad, because a pull request's plan does not refresh and its role IDs are copied values
  (step 3d-5b): drift appears only in `main`'s plans.
* Bad, because the backend may call AWS STS at `init` (credential validation), outside the S3
  ranges (INFERRED; the backend's `skip_credentials_validation` is checked in step 3d-5c).

### Confirmation

Step 3d-5e: a fork's pull request and one from another author get no plan; a pull request's job
cannot reach the OpenStack API VIPs, GitHub, or `core`'s SSH; it holds no OpenStack credential
and cannot read `/etc/akasha`; a commit is planned once, also after the agent restarts; the
check run shows a summary, not the plan; a stopped agent alerts on Discord.

## More Information

Related: ADR-0060, ADR-0066, ADR-0067, ADR-0068, ADR-0069, ADR-0070.

## Updates

* 2026-12-09 (P3 step 3d-5, before any code; owner's choice): **pull-request plans follow the
  production model**, replacing "no OpenStack credential, `-refresh=false`" above and in
  ADR-0068. Preparing step 3d-5b showed its cost: the L2 code would need copied role IDs and a
  switch for pull requests, any lookup in the code would break, and no drift would show on a
  pull request. Atlantis, Spacelift and HCP Terraform plan pull requests with real credentials
  and protect them by who may trigger a run, short-lived per-run credentials and an apply on
  `main` only (HashiCorp: the plan permission equals the write permission; AWS-style read-only
  plan roles cannot be had on OpenStack, experiment 3d-1).
  * **Plans are full** (`tofu plan` with refresh, still `-lock=false` for pull requests); the
    L2 code keeps its data sources.
  * **Triggers**: the owner's pull requests from this repository plan on each new head commit;
    Renovate's plan only after the owner comments `/plan` on them; forks never.
  * **Credentials per job**: the agent reads `tofu-l2`'s application credential (through a
    `tofu-main` token it creates for itself), gets a Keystone token with it, and gives the job
    only that token (`OS_TOKEN`, which the OpenStack provider 3.5.1 accepts), the `tofu-pr`
    token for the state and the `runner-pr` AWS session; it revokes the Keystone token when
    the job ends. The job never holds the application credential.
  * **Keystone tokens are short and revocable**: Kolla-Ansible 2026.1 sets
    `fernet_token_expiry: 86400` and `revoke_by_id = false` (VERIFIED in its
    `group_vars/all/keystone.yml` and `keystone.conf.j2`), so a token leaked from a job would
    last a day and could not be revoked. The owner chose both: tokens of one hour (Keystone's
    own default) and revocation by ID (step 3d-5b, a change of L1 with its own plan).
  * **The job's network** also reaches the OpenStack API VIP, on the APIs' ports only (not
    Horizon, not noVNC); the nodes' firewall opens them to the runner (step 3d-5b).
  * The job sets `HOME` itself: the L2 image's path uses `pathexpand("~")`.
  * Residual risk: a pull request of the owner's account, if taken over, runs code holding an
    admin token for at most an hour, from the lab; the same trade-off the platforms make.
  * The steps become: 3d-5b Keystone tokens and the firewall opening; 3d-5c `tofu` and the
    provider mirror; 3d-5d the agent's code and tests; 3d-5e deployment and the Confirmation
    (a pull request's job holds no application credential and its token is revoked after it).
* 2026-12-09 (P3 step 3d-5b, independent review of the code, Keystone `stable/2026.1` source):
  **correction**. Keystone revokes a single token whatever `revoke_by_id` says: `DELETE
  /v3/auth/tokens` always records a revocation event by the token's audit ID, checked at every
  validation; the option only touches the deprecated PKI revocation list and a cache
  invalidation for group roles. "Could not be revoked" above is wrong, and no override is
  needed: only `fernet_token_expiry: 3600` is set, with `fernet_key_rotation_interval: 259200`
  kept explicitly (derived from the new expiry, Kolla's cron generator would rotate the keys
  every 48 h, 48 h, 72 h, a little too early for the two-day expired-token window). The
  services' keystonemiddleware caches a validated token for 300 s: a revoked job token still
  works at Nova, Neutron, Cinder, Glance and Octavia for up to five minutes. Horizon logins now
  end one hour after login.
* 2026-12-09 (P3 step 3d-5b done):
  * os-ctl01's firewall: from the runner, `10.10.0.101` answers on 5000, 8774, 9696 and 9876,
    while 443, 6080, 8780 and the internal VIP's 5000 stay closed; HTTPS to
    `api.akasha.internal:5000/v3` returns 200 (DNS and the lab's CA); the bastion keeps 443,
    5000 and 6080.
  * Before the change, a token revoked with `openstack token revoke` was refused at once (HTTP
    401) with `revoke_by_id = false`: the correction above, seen on the lab.
  * `reconfigure -t keystone` (failed=0) restarted `keystone` and `keystone_fernet` only; a new
    token expires one hour after its issue (it was a day), and revocation still works (401). On
    os-ctl01 the rendered `keystone.conf` holds `expiration = 3600`, `allow_expired_window =
    172800`, `max_active_keys = 3`; the fernet crontab (Sunday and Wednesday, 00:00) and the
    three keys are unchanged (same names, same SHA-256). `lab-health.sh` passed.
* 2026-12-09 (P3 step 3d-5c, owner's choices): **the provider mirror** is filled by Ansible from
  the lock files of `main`; before planning a pull request whose lock file selects a version the
  mirror lacks (a provider upgrade by Renovate or the owner), the agent adds it with `tofu
  providers mirror` from that lock file, outside the job's sandbox, and only for a pull request
  allowed to plan (the owner's, or Renovate's after `/plan`): OpenTofu 1.13.9 checks the
  registry's checksums and signature before a package becomes visible in the mirror
  (`internal/command/providers_mirror.go`), and `tofu init` checks it again against the lock
  file (`internal/providercache/installer.go`). **The CI's backend configuration** skips the
  STS credential check, the account-ID lookup and the EC2 metadata, so that a job reaches S3
  only: STS has no published address range of its own.
* 2026-12-09 (P3 step 3d-5c done, runbook [runner.md](../runbooks/runner.md)): the runner has
  OpenTofu 1.13.9, a mirror holding `terraform-provider-openstack_3.5.1_linux_amd64.zip` from
  `main`'s lock file, the jobs' CLI configuration (mirror only) and the CI's backend
  configuration of L2 (root-only). The role's check, `tofu init -backend=false
  -lockfile=readonly` of the L2 stack as a dynamic user with no network at all, succeeded; a
  second run changed nothing.
* 2026-12-09 (P3 step 3d-5d, the agent's code, `infra/agent/`): details fixed by the code.
  * Renovate's approval is the owner's comment `/plan <sha>`, at least 7 hex digits of the pull
    request's head commit, never edited: a new commit needs a new `/plan`, and no clock is
    trusted.
  * The job's secrets reach it through systemd's `LoadCredential` (files only the job's user
    reads), never through the unit's environment, which any local user can read.
  * The job reaches the runner's resolver stub (`127.0.0.53`, systemd-resolved, which forwards
    to the router) instead of `10.10.0.1`: the DNS residual risk above is unchanged.
  * The L2 stack's encryption takes OpenBao's address from `BAO_ADDR` (the laptop's tunnel or
    the runner's `https://core.akasha.internal:8200`): `address` is removed from
    `encryption.tf` (OpenTofu 1.13.9 reads `BAO_ADDR` when it is not set, `config.go`).
  * A check run left "in progress" by a crash for more than 30 minutes is closed as timed out,
    and the commit is planned again.
