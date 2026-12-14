---
status: accepted
date: 2026-12-08
decision-makers: dhuy21
---

# CI runs OpenTofu through a pull-based agent on a runner VM

## Context and Problem Statement

ADR-0032 decided that CI applies the layers L2 and L3, with the states in AWS S3 encrypted by
OpenBao Transit (ADR-0067), and that the GitHub-hosted runner would join the tailnet, SSH to a
forced-command wrapper on the bastion, and hand it a GitHub OIDC token; the wrapper would run
`tofu` in a sandbox. Its open questions were the runner's SSH authentication (B12), the tailnet
policy for CI (B15) and the bastion's memory (A25). P3 step 3c applied L2 by hand from the
laptop (ADR-0066). Before writing the wrapper (step 3d), the owner asked for a review of how
professional teams run infrastructure CI into a private network, and set the goal: a
production-grade pipeline.

Facts found on 2026-12-08:
* `plan` runs code. HCP Terraform: "the plan permission is equivalent to the write
  permission", and it "cannot prevent malicious Terraform configuration from exfiltrating
  sensitive data during plan operations". VERIFIED:
  https://developer.hashicorp.com/terraform/cloud-docs/architectural-details/security-model;
  Atlantis says the same of `data "external"` (https://www.runatlantis.io/docs/security).
* A same-repository pull request writes its own workflow file: its author can request an OIDC
  token with any audience and name any environment; fork pull requests get no token. Since
  2026-07-15 the `sub` of repositories created or transferred after that date carries
  `OWNER@ID/REPO@ID` (this repository was created on 2026-10-22). Tokens last about five
  minutes, and OpenBao's JWT login keeps no record of `jti`. Tailscale SSH bypasses `sshd`'s
  `ForceCommand`, and OpenBao's SSH CA lets a requester replace `force-command`. VERIFIED:
  https://docs.github.com/en/actions/reference/security/oidc,
  https://github.blog/changelog/2026-04-23-immutable-subject-claims-for-github-actions-oidc-tokens/,
  `openbao` `internal/builtin/credential/jwt/path_login.go`,
  `internal/builtin/logical/ssh/path_issue_sign.go`, `tailscale` `ssh/tailssh/tailssh.go`.
* Every tailnet client reaches the lab as `10.255.255.1` (ADR-0008): the nodes' firewall
  (ADR-0065) could not tell a CI node on the tailnet from the owner's laptop.
* Platforms that run infrastructure code inside private networks use agents that only connect
  out (HCP Terraform agents, Spacelift workers, Scalr agents, tofu-controller); Atlantis and
  the self-hosted orchestrators of Digger and Stategraph need a public webhook endpoint; GitHub
  says self-hosted runners "should almost never be used for public repositories". VERIFIED:
  https://developer.hashicorp.com/terraform/cloud-docs/agents/requirements,
  https://docs.spacelift.io/concepts/worker-pools, https://docs.scalr.io/docs/requirements,
  https://www.runatlantis.io/docs/deployment,
  https://docs.github.com/en/actions/reference/security/secure-use. tofu-controller's Branch
  Planner polls pull requests and reads `!replan` comments
  (https://flux-iac.github.io/tofu-controller/branch-planner/).
* Experiment 3d-1 (on the lab): a user with `reader` on the projects `admin` and `k8s` cannot
  plan L2. Keystone refuses the domain and the role list (403), and the plan is wrong: the
  three private flavors "will be created" and `ext` "will be updated" (its `provider:*`
  attributes are admin-only). `tofu plan -refresh=false` with no OpenStack credential at all
  fails only on the two `openstack_identity_role_v3` data sources: the provider authenticates
  when first called.
* Only GitHub Apps create check runs; rulesets can require a check from one App
  (`integration_id`), as `main`'s ruleset already does for `lint`; the Renovate App installed
  in the organisation holds `checks: write`. An App's private key never expires; GitHub advises
  keeping it in a key vault, sign-only. OpenBao 2.7 Transit imports an RSA key
  (`transit/keys/<k>/import`, PKCS#8 wrapped with the transit wrapping key) and signs
  RSASSA-PKCS1-v1_5 SHA-256, which is RS256. VERIFIED: https://docs.github.com/en/rest/checks/runs,
  https://docs.github.com/en/rest/repos/rules,
  https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/managing-private-keys-for-github-apps,
  https://openbao.org/docs/api/secret/transit/; the same pattern with Vault/OpenBao:
  https://github.com/andreaso/hv4gha, with cloud KMS: https://github.com/octo-sts/app.

## Decision Drivers

* No path from the internet or from CI into the lab; no lab credential and no decrypted state
  outside the lab; no secret stored in GitHub.
* Code that is not on `main` never holds a cloud credential.
* Every apply is a plan the owner saw, of a commit on `main`, confirmed by the owner.
* Fails closed; one person can run, repair and understand it; the pieces are those that
  platforms use, not a custom security protocol.

## Considered Options

* The SSH forced-command wrapper on the bastion, corrected after the research (ID-based claims,
  `jti` cache, read-only plan credential, provider mirror, systemd sandbox) — ADR-0032.
* A self-hosted GitHub Actions runner in the lab.
* A GitHub-hosted runner on the tailnet running `tofu` itself.
* A SaaS platform with a private agent (HCP Terraform runs no OpenTofu; Spacelift's private
  workers need a paid plan; Scalr and env zero have free tiers, env zero's agent needs
  Kubernetes).
* A GitOps controller in Kubernetes (tofu-controller, Crossplane): it needs a cluster, which L2
  and L3 create.
* **A pull-based agent in the lab** that polls GitHub's API and reports through a GitHub App.

## Decision Outcome

Chosen by the owner on 2026-12-08: **a pull-based agent in the lab**. It replaces the part
"Where CI runs `tofu`" of ADR-0032 and everything that follows from it (the wrapper, its SSH
authentication, the OIDC tokens to AWS and OpenBao, the CI tag on the tailnet). The states,
their bucket and their encryption stay those of ADR-0032 and ADR-0067; GitHub Actions keeps the
static checks (`lint`), without secrets.

* **Where.** A dedicated VM `runner` on the management network, 1 GiB, created by the L0 stack
  once insa's memory allows it (ADR-0030): apart from the bastion and its Kolla and Ansible
  keys. It accepts no connection but the owner's SSH; it connects out to GitHub's API, AWS S3,
  OpenBao on `core` and the OpenStack APIs.
* **The agent.** A small service in Python (the repository's toolchain), run by systemd. Every
  30 to 60 seconds it polls GitHub's REST API with conditional requests. Each job runs `tofu`
  in a transient systemd unit (`DynamicUser`, `ProtectSystem=strict`, private `/tmp`,
  `IPAddressDeny=any` with an allow-list per job, memory and time limits), with providers only
  from a filesystem mirror the owner fills from `main` (`provider_installation` without
  `direct`); the lock file of a pull request is not trusted.
* **Identity on GitHub.** A GitHub App owned by the organisation, its webhook off, installed on
  `akasha` only: metadata and contents read, pull requests read, issues write (reactions),
  checks write. Each cycle mints a one-hour installation token narrowed to that repository and
  the permissions the task needs. The App's private key is imported into OpenBao Transit
  (`exportable=false`, no plaintext backup); the agent may only call `transit/sign` on it, so
  the key never lies on the runner. Results are check runs named per layer (`tofu-plan · l2`),
  required in `main`'s ruleset with the App's `integration_id`, so that no other App or user can
  satisfy them. The repository is public: a check holds only a summary (counts and resource
  addresses); the full plan stays in the lab.
* **Pull requests: a plan without credentials.** Only pull requests from this repository,
  opened by the owner or Renovate (numeric user IDs), never from a fork. The plan runs with
  `-refresh=false -lock=false` and **no OpenStack credential**: it compares the code with the
  last state. The sandbox reaches only the state's bucket (read) and OpenBao (decrypting the
  state with `tofu-l2`). The two role IDs come from a committed variable, checked against the
  role names by a `check` block that only warns (INFERRED, verified when the code is written).
  The L2 state holds no secret (ADR-0066, ADR-0067).
* **`main`: a plan with credentials, then `/apply`.** After a merge, the agent plans the merge
  commit with refresh and `tofu-l2`'s credential, saves the encrypted plan file on the runner's
  disk, and posts its summary on the pull request. It applies that file only when the owner
  comments `/apply <sha>` on the merged pull request and every condition holds: the comment's
  author is the owner's numeric user ID, the comment was never edited and is newer than the
  plan, `<sha>` is the planned commit and still the head of `main`, and the comment still exists
  when re-read just before the apply. It acknowledges with reactions and ignores its own
  comments. A stale plan is refused by OpenTofu.
* **Drift.** Every night the agent plans `main` with refresh. No change: a ping to
  healthchecks.io; a change or an error: `/fail` with the summary (ADR-0064's path to Discord).
  A silent agent misses its ping, which alerts too.
* **Dropped.** The bastion wrapper, the CI node on the tailnet, a read-only OpenStack user for
  plans (`tofu-l2-plan`), GitHub OIDC for this pipeline. Open questions B12 and B15 no longer
  apply; A25 becomes the runner's memory.

Decided at the implementation steps, each with its plan: the runner's identities to AWS (the
state's bucket) and to OpenBao (AppRole or other); the firewall openings (the nodes' API VIPs,
OpenBao on `core`, the router); the sandbox's exact allow-lists; the agent's storage of its
progress; the App's creation and the key's import, done by the owner.

### Consequences

* Good, because nothing enters the lab: no webhook, no CI node, no SSH key or OIDC trust in
  GitHub, no secret in GitHub at all.
* Good, because code that is not on `main` never holds a cloud credential, and an apply needs
  both a merge and the owner's comment on a plan the owner saw.
* Good, because it is the architecture of the platforms (an agent that connects out, checks
  through a GitHub App, a key in a vault, sign-only), on the lab's own pieces.
* Good, because drift and a dead agent are both alerted.
* Bad, because the agent is custom code to write, test and keep tight, and the runner is one
  more VM on insa's memory.
* Bad, because a pull request's plan does not refresh: drift appears only in the nightly plan
  and in the plan after the merge.
* Bad, because the GitHub App's key lives as long as it is not rotated, and the owner holds it
  on the laptop once, to import it.
* Bad, because approvals are comments: their checks (author ID, no edit, SHA) are the agent's.

### Confirmation

Before the first apply by the agent: a fork's pull request gets no plan; a pull request's plan
runs with no OpenStack credential and cannot reach the APIs; a check of the same name from
another App does not satisfy the ruleset; `/apply` from another user, edited, with another SHA,
or older than the plan is refused; a deleted comment is not applied; a plan made stale by a
state change is refused; the key cannot be read from OpenBao; the nightly plan alerts on a
drift made by hand and on a stopped agent; the runner's memory during a plan and an apply is
measured.

## More Information

Research of 2026-12-08 (three independent passes): the CI patterns above, GitHub's OIDC and
environments, OpenBao's JWT and SSH engines, sandboxing on Linux
(https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html), the
2025–2026 supply-chain incidents (tj-actions, CVE-2025-30066; Trivy, CVE-2026-33634; the
`pull_request_target` campaigns; `pull_request_target` blocked by default in public
repositories since 2026-12-02), and GitHub Apps
(https://docs.github.com/en/rest/authentication/permissions-required-for-github-apps).
Related: ADR-0008, ADR-0013, ADR-0030, ADR-0032, ADR-0049, ADR-0064, ADR-0065, ADR-0066,
ADR-0067.

## Updates

* 2026-12-09 (P3 step 3d-3a): **the runner has 512 MiB**, not 1 GiB, and `insa`'s minimum
  becomes 1.5 GiB, with an alert on `insa`'s memory built before the runner
  ([ADR-0069](0069-runner-memory-and-insa-minimum.md)). Measured on the bastion: `tofu` with
  the OpenStack provider 3.5.1 peaks at 75 MiB when it loads the whole provider. The runner is
  `10.10.0.13` on `br-mgmt`, the first VM the OOM killer takes. Its openings come with the
  steps that use them: OpenBao on `core` in step 3d-4, the OpenStack API VIPs in step 3d-6.
* 2026-12-09 (P3 step 3d-4a): the runner's identities are decided in
  [ADR-0070](0070-runner-identities-approle-and-roles-anywhere.md): an OpenBao AppRole bound to
  the runner's address, with job tokens from two token roles (`tofu-pr`, `tofu-main`), and IAM
  Roles Anywhere with the lab's intermediate CA for the state's bucket.
* 2026-12-09 (P3 step 3d-4d): the GitHub App is `akasha-ci-agent` (App ID 6134469), owned by
  the organisation, installable on it only, installed on `akasha` only (installation
  190882048), with metadata, contents and pull requests read, checks and issues write, no
  event and its webhook off (read back through GitHub's API). Its private key is imported into
  `transit/keys/github-app` (RSA 2048, not exportable, no plaintext backup, not deletable);
  the agent's policy may only sign with it; the downloaded `.pem` is shredded once the
  runner's check passes (owner's choice: a lost key is replaced on GitHub, not restored;
  `shred` on the laptop's unencrypted SSD is best effort, so a suspect key is deleted on
  GitHub). The key also lives, encrypted, in `core`'s Raft snapshots, and the admin could make
  it exportable: "not restored" is a rule, not something OpenBao enforces.
  * Results (2026-12-09): the key was imported (RSA 2048, not exportable, no plaintext backup,
    not deletable, imported; its public key equal to the `.pem`'s; export refused), with swap
    off and the temporary copy on a tmpfs shredded. `akasha-runner-github-check` passed its 15
    checks: Transit signs the JWT, GitHub accepts it as the App, an installation token narrowed
    to metadata and contents read sees only `akasha-platform/akasha`, cannot create a check
    run, is revoked and then refused; the agent can neither read the key's settings, make it
    exportable, export it nor back it up; a pull request's job token cannot sign. The `.pem` was
    then shredded, and no restic snapshot had held it.
  Runbook [github-app.md](../runbooks/github-app.md).
* 2026-12-09 (P3 step 3d-5a): the pull-request plans are detailed in
  [ADR-0071](0071-ci-agent-pull-request-plans.md): a standard-library Python service, the
  commit's tarball, sandboxed jobs reaching only DNS, OpenBao and the S3 ranges of
  `eu-west-3`, check runs as the agent's record, a heartbeat to healthchecks.io.
* 2026-12-09 (P3 step 3d-5, owner's choice): **pull-request plans use credentials after all**,
  as production platforms do: full plans with a per-job Keystone token of one hour, revoked
  after the job; only the owner's pull requests plan by themselves, Renovate's on the owner's
  `/plan`. "A plan without credentials", the committed role IDs and the `check` block above
  are dropped. Details: [ADR-0071](0071-ci-agent-pull-request-plans.md) Updates.
* 2026-12-10 (P3 step 3d-6a): the plans of `main`, `/apply`, the drift plan and the ruleset are
  detailed in [ADR-0072](0072-ci-agent-main-plans-applies-and-drift.md): every pull request
  carries the check (`skipped` when L2 is untouched), a plan of `main` waits 24 hours at most,
  the drift plan uses the pull requests' credentials without the state lock, and the Debian
  image leaves the stack the runner applies.
* 2026-12-14 (P3 step 3d-7): **the Confirmation**, item by item ("lab" was shown on the lab,
  "unit" rests on the agent's unit tests, by the owner's choice):
  * a fork's pull request gets no plan: unit, with the journal's reason (step 3d-5e);
  * a pull request's plan without OpenStack credentials: replaced (Updates, step 3d-5) by a
    Keystone token per job, revoked after it, inside a sandbox reaching only DNS, OpenBao, the
    S3 ranges and the API VIP: lab, the sandbox's probe (step 3d-5e);
  * a check of the same name from another source: lab for a commit status (refused,
    ADR-0072 Updates); another App's check run not tried, the ruleset naming the App's
    `integration_id`;
  * `/apply` with another SHA, another plan or edited: lab (ADR-0072 Updates); from another
    user, older than the plan, deleted before the apply, or on a plan made stale by a state
    change: unit;
  * the App's key out of reach: lab, export refused (step 3d-4d above);
  * a drift made by hand alerted the next night, and a stopped agent alerted: lab (ADR-0072
    Updates, step 3d-5e);
  * the runner's memory during plans and applies: lab ([ADR-0069](0069-runner-memory-and-insa-minimum.md)
    Updates, open question A25 answered).
