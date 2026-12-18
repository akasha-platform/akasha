---
status: accepted
date: 2026-12-10
decision-makers: dhuy21
---

# The CI agent on `main`: plans after a merge, `/apply`, the nightly drift plan and the ruleset

## Context and Problem Statement

ADR-0068 chose a pull-based agent that plans pull requests, plans `main` after a merge, applies
that plan when the owner comments `/apply <sha>` on the merged pull request, plans `main` every
night for drift, and is required by `main`'s ruleset. ADR-0071 built the first part: since step
3d-5e the agent plans the owner's pull requests that change L2. Until the rest exists, a merge
changes nothing in the lab, L2 is still applied by hand from the laptop, a drift made by hand
goes unnoticed, and a pull request with a failed plan can be merged. Step 3d-6 builds the rest;
this ADR settles its details. How does a plan of `main` wait for `/apply`, which pull requests
must carry the check, what does the drift plan hold, and where does the Debian image come from
once L2 is applied by the runner?

Facts found on 2026-12-10:
* A ruleset's conditions match refs only: a required check cannot be limited to pull requests
  that change some paths. A required check that is never reported blocks the pull request
  ("Waiting for status to be reported"); GitHub's advice is "Avoid requiring workflows that can
  be skipped". `success`, `skipped` and `neutral` satisfy a required check; with
  `integration_id`, only that App can. VERIFIED:
  https://docs.github.com/en/rest/repos/rules,
  https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks,
  https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets.
  Atlantis reports a success "0/0 projects planned" on pull requests that change no project,
  "because some users require the Atlantis status to be passing for all pull requests"
  (`server/events/plan_command_runner.go`).
* A saved plan file holds the configuration, the provider locks and the state it was made from,
  and plan encryption covers the whole file. Applying it refuses another state lineage, a newer
  state serial ("Saved plan is stale"), other provider locks and another OpenTofu version; the
  state lock is released when the plan ends. Credentials given as environment variables are not
  stored in it. VERIFIED in OpenTofu 1.13.9: `internal/plans/planfile/doc.go`, `writer.go`,
  `tfplan.go`, `internal/backend/local/backend_local.go`, `backend_plan.go`,
  `internal/depsfile/locks.go`; https://opentofu.org/docs/cli/commands/apply/.
* Platforms that apply after a merge serialise the runs of a stack and discard old plans:
  Spacelift discards a plan left unconfirmed for seven days, HCP Terraform discards stale saved
  plans, Atlantis refuses an apply when the base branch moved (`undiverged`). Drift detection is
  a scheduled plan that never applies: Spacelift (read credentials possible, cron), HCP
  Terraform health assessments (every 24 hours), env0 (daily on its free tier). VERIFIED:
  https://docs.spacelift.io/concepts/run, https://docs.spacelift.io/concepts/stack/drift-detection,
  https://developer.hashicorp.com/terraform/cloud-docs/workspaces/health,
  https://www.runatlantis.io/docs/command-requirements,
  https://docs.envzero.com/docs/drift-detection.
* The Debian image (ADR-0066) is uploaded from a file on the laptop (`local_file_path`). In the
  OpenStack provider 3.5.1 the image's `name` is updated in place (`ForceNew: false`) and the
  provider opens the file only when it creates the image (VERIFIED,
  `openstack/resource_openstack_images_image_v2.go`). With `local_file_path` ignored, a new
  Debian build in `images.json` would rename the old image instead of uploading the new one
  (INFERRED from the schema), and a job on the runner cannot create the image at all: the file
  is on the laptop, the runner has no Internet and the job may not write a file over 256 MiB.
  Image pipelines (Packer, OSISM's `openstack-image-manager`) publish images apart from the
  stacks that use them.
* Renovate can push to every branch but `main` (ADR-0024, accepted risk B1 in ADR-0071). A
  branch ruleset can restrict creations, updates and deletions, with an allow-only bypass list
  (organisation admins, roles, teams, Apps). Renovate's commits on this repository are signed by
  GitHub (`verified: true` on pull requests #143 and #124, read through the API).

## Decision Drivers

* Every apply is a plan the owner saw, of the head of `main`, confirmed by the owner (ADR-0068).
* Fail closed: a missing, old or doubtful plan is never applied.
* No pull request blocked by a check that cannot come.
* The least privilege that works; one person can run and repair it.

## Considered Options

* Required check: the agent reports on every pull request (`skipped` when L2 is untouched) ·
  not required.
* Pull requests up to date with `main` before a merge ("strict") · not required, the plan after
  the merge being the one applied.
* How long a plan of `main` waits for `/apply`: 24 hours · seven days (Spacelift).
* The image: out of the stack the runner applies (uploaded from the laptop, looked up by L2) ·
  Glance's `web-download` · kept in L2 and applied from the laptop with `-target`.
* The image's upload: `scripts/fetch_image.py` extended · a separate stack `l2-images`.
* The drift plan: the pull requests' narrow credentials without the state lock · `main`'s
  credentials with the lock.
* Applies of L2 from the laptop once the runner applies: only in an emergency · as before.
* An apply's time limit: 45 minutes · 13 minutes as a plan.

## Decision Outcome

Chosen by the owner on 2026-12-10, each first option above.

* **Every pull request gets `tofu-plan · l2`**: a plan when it changes L2 (ADR-0071's rules),
  `skipped` ("does not change L2") otherwise, in progress while one of Renovate's waits for the
  owner's `/plan`. The check is required in `main`'s ruleset with the App's `integration_id`;
  a pull request the agent did not report (a fork that changes L2, an agent down) stays
  blocked. "Strict" was to be turned off; the owner kept it on (Updates, 2026-12-12).
* **Plans of `main`.** When `main`'s head changes, the agent plans it (refresh, state lock,
  `tofu-main` token, `runner-main` AWS session, a Keystone token revoked after the job) into an
  encrypted plan file kept root-only on the runner with its commit, time and hash. It keeps
  only the latest plan. It reports a check run `tofu-plan · l2` on the commit and, when the plan
  has changes, a comment on the merged pull request with the summary and the exact command
  `/apply <sha>`. A commit with no merged pull request is planned but cannot be applied.
* **`/apply <sha>`** on the merged pull request applies that plan file only when: the author is
  the owner's numeric ID, the comment was never edited and is newer than the plan, `<sha>` is
  the planned commit and still `main`'s head, the plan is under 24 hours old and its hash
  unchanged, and the comment still exists when re-read just before the apply. The apply runs
  in a fresh checkout of the same commit at a fixed path, `tofu init -lockfile=readonly`,
  `tofu apply -lock-timeout=5m <plan>`, in the job's sandbox for at most 45 minutes. OpenTofu
  refuses a stale plan. The result is a check run `tofu-apply · l2` and reactions on the
  comment (seen, done, refused); a refused or failed apply is never retried: the agent plans
  again and the owner reads the new plan. `/plan <sha>` on the merged pull request re-plans
  `main`'s head (an expired plan).
* **The drift plan** runs once a night: `main`'s head, refresh, `-lock=false`, the pull
  requests' credentials (`tofu-pr`, `runner-pr` read-only, a Keystone token; OpenStack has no
  read-only role that can plan L2, experiment 3d-1). No change: a ping to a new healthchecks.io
  check `akasha-l2-drift` (period one day); a change or an error: `/fail` with the summary,
  which reaches Discord (ADR-0060). It never applies.
* **The Debian image leaves L2's applied resources.** `scripts/fetch_image.py` fetches the
  pinned build, checks its SHA-512 and uploads it from the laptop under the build's name,
  shared with the project `k8s`. L2 looks it up with a data source by name and Glance's
  `os_hash_value` (the SHA-512 Glance computes), so a missing or different image fails the plan;
  a `removed` block with `destroy = false` takes the current image out of L2's state without
  deleting it (OpenTofu `removed` blocks, VERIFIED in the 1.13.9 docs,
  `website/docs/language/resources/syntax.mdx`). A new build is a new upload, never a rename.
* **The laptop plans L2 but applies it only in an emergency** (the agent or the runner down),
  by a runbook; the state has one writer.
* **Renovate is kept to its branches**: a branch ruleset restricts creations, updates and
  deletions on every branch but `main` and `renovate/**`, bypassed by the organisation's admins
  only. It closes risk B1 of ADR-0071.
* **The steps**: 3d-6b the agent's code (skipped checks, plans of `main`, `/apply`, `/plan`
  on `main`, drift), L2's image lookup and the script, unit tests, an independent review;
  3d-6c deployment, the first apply by the agent (the image's removal from the state, which
  changes nothing in OpenStack), the emergency runbook; 3d-6d the rulesets and the Confirmation
  below.

### Consequences

* Good, because a merge of L2 is applied only after the owner saw the plan of `main`'s exact
  head, and OpenTofu itself refuses a plan made stale since.
* Good, because no pull request waits for a check that cannot come, and only the App can pass
  it.
* Good, because a drift made by hand is reported the next morning, with credentials that cannot
  write the state.
* Good, because the image is checked against its pin where it is downloaded, and a new build
  is a new image.
* Bad, because the agent grows: comments, reactions, plan files on disk, a schedule. Its tests
  and the review carry that risk.
* Bad, because a failed apply after a merge needs a new pull request to fix (Atlantis applies
  before merging for this reason).
* Bad, because a new Debian build needs the owner's upload before L2's plan passes.
* Bad, because pushes to other branches than `main` and `renovate/**` need an admin, the owner.

### Confirmation

Step 3d-6d: a pull request that does not change L2 can be merged with `tofu-plan · l2`
skipped; a check of the same name from another App or a commit status does not satisfy the
ruleset; `/apply` from another user, edited, with another SHA, older than the plan, after 24
hours or deleted before the apply is refused; a plan made stale by a state change is refused;
a drift made by hand alerts the next night; Renovate cannot push outside `renovate/**`; the
runner's memory during an apply is measured (A25).

## More Information

Research of 2026-12-10 (three independent passes): GitHub rulesets and checks, OpenTofu saved
plans and the platforms' apply and drift flows, Glance image import (OpenStack provider 3.5.1,
Glance's interoperable import, Kolla-Ansible 2026.1). Related: ADR-0024, ADR-0060, ADR-0066,
ADR-0068, ADR-0070, ADR-0071.

## Updates

* 2026-12-10 (P3 step 3d-6b, part A, PR #196, deployed): every pull request that does not
  change L2 gets `tofu-plan · l2` "skipped" ("Not changed"), once per commit; the ten open
  pull requests got it within a minute of the deployment.
* 2026-12-10 (P3 step 3d-6b, part B, PR #197; owner's choices): the upload is
  `fetch_image.py <image> --upload` with `tofu-l2`'s application credential of the L2 session
  and the standard library (no SDK); the image's share with `k8s` stays in L2. Glance's
  `os_hash_value` is not a field of gophercloud's image: it reaches the data source's
  `properties` (VERIFIED, gophercloud v2.16.0 `images/results.go`, provider 3.5.1
  `data_source_openstack_images_image_v2.go`), where a postcondition checks it with the size.
  The agent's plan of PR #197 on the lab: `0 to add, 0 to change, 0 to destroy, 1 to forget`.
* 2026-12-10 (P3 step 3d-6b, part C1, owner's choices): part C is split into C1 (plans of
  `main`, `/apply`, `/plan`) and C2 (the drift plan). A restart of the agent drops `main`'s
  plan and plans `main`'s head again (an `/apply` older than the new plan's comment is
  ignored). While a job runs, the agent pings healthchecks.io every minute (an apply may last
  45 minutes; the check's grace is shorter). Details fixed by the code:
  * **Credentials.** A job's OpenBao token is a child of the agent's and dies with it; the
    agent's token lasts an hour and is not renewed (VERIFIED, `openbao/runner.tf`,
    `akasha_agent/openbao.py`). Before an apply the agent logs in again, then takes a
    `tofu-main` token narrowed to `tofu-l2-state` for 3600 s, a `runner-main` AWS session of
    3600 s (the profile's maximum, runbook `aws-runner.md`) and a Keystone token (3600 s); the
    apply's runtime (2700 s) must leave 600 s to these, for init and a graceful stop
    (`config.py`). The plan of `main` uses
    the same narrowed token for 900 s and a 900-second `runner-main` session.
  * **The plan of `main`** runs with `-lock-timeout=2m`, `tofu show` reads the saved plan, which
    the agent moves to `/var/lib/akasha-agent/plans/main/l2.tfplan` (root-only, hidden from the
    jobs) with its SHA-256. The plan and the apply use the same work path
    (`/var/lib/akasha-agent/work/main-l2/`). `-detailed-exitcode` 2 (resources or outputs)
    keeps the plan; the comment's time on GitHub is the plan's time for "newer than the plan",
    so the runner's clock does not matter there; the runner's clock measures the 24 hours.
  * **`/apply` and `/plan`** are read only on the merged pull request of a plan with changes
    waiting; `/plan` with another SHA than `main`'s head is refused. A refusal gets a reaction
    -1 and a reply with the reason (none is secret). The apply's plan file is checked against
    its SHA-256 when it is copied into the commit's stack (`.akasha-main.tfplan`, read by the
    job's user; OpenTofu encrypts it). The check run's title is OpenTofu's own "Apply complete!"
    line, matched strictly.
  * **The installation token** now asks for `issues: write` (comments and reactions); the
    installation has it (VERIFIED, `GET /orgs/akasha-platform/installations`, 2026-12-10).
* 2026-12-10 (P3 step 3d-6b, part C1, independent review; owner's choices on the three design
  points): ten findings, all fixed but one deferred.
  * **The command names the plan**: `/apply <sha> <plan ID>`, the plan ID being the first 12
    hex of the kept plan file's SHA-256, shown in the agent's comment. A commit can be planned
    twice (a restart, `/plan`) with different results; `/apply <sha>` alone could apply a plan
    the owner never read.
  * **An apply stops gracefully**: its unit has `KillSignal=SIGINT` (OpenTofu's interrupt: the
    calls under way end, the state is written, the lock released) and `TimeoutStopSec=300`; the
    agent stops the unit before it revokes the Keystone token; the role `runner_agent` refuses
    to deploy while an apply runs. A crash of the runner during an apply stays a risk: the
    runbook gives `tofu force-unlock`.
  * Fixed by the code: the plan file handed to the apply was 0600 under the agent's umask and
    the job could not read it (every apply would have failed); the plan's summary lists every
    action but no-op and read (`forget` then `create`, imports, outputs too) and the comment is
    cut below GitHub's limit; a failed plan of `main` (a lock held) is tried again after 10
    minutes; `main`'s check runs left "in progress" by a stop are closed; every `/apply` gets an
    answer even when GitHub fails; a job that outlives its limits is an agent error.
  * Deferred (owner): revoking each job's OpenBao token and AWS session when it ends, and the
    agent's previous token on a new login (open question B26).
* 2026-12-10 (P3 step 3d-6b, part C2, owner's choices): **the drift plan** runs at 03:00 Paris
  time (time zone from the runner's tzdata, checked at the agent's start and by the role), and
  once after a start past that hour; it is scheduled inside the agent's loop, so that it never
  runs beside another job. A drift that stays pings `/fail` every night; healthchecks.io
  notifies only the changes of state. An agent error is tried again after 10 minutes without a
  ping: a night without any ping alerts after the check's grace (2 hours). A merge not applied
  yet shows as a drift, which it is (`main` differs from OpenStack). The check
  `akasha-l2-drift` (period 1 day, grace 2 hours) and its ping URL in `runner_agent.yml` come
  with the deployment, step 3d-6c.
* 2026-12-12 (P3 step 3d-6c, owner's choice): **the App gets pull requests write.** The first
  plan of `main` on the lab could not post its comment on the merged pull request: HTTP 403
  with `issues: write` and `pull_requests: read`. GitHub's own permission data lists the
  endpoint under both permissions as "any one of" (VERIFIED, `github/docs`,
  `server-to-server-permissions.json`); on a pull request it is the pull requests permission
  that counts (INFERRED from the refusal; the agent logged only the status). Options: pull
  requests write, as Atlantis, HCP Terraform and Spacelift ask; or the plan and `/apply` on a
  dedicated issue, which keeps the App narrower but moves the command away from the change and
  changes more code. Chosen: pull requests write. The App may then also edit, close and review
  pull requests; the agent calls none of those endpoints, and without contents write it can
  neither push nor merge. A refusal of GitHub now carries its message and the
  `X-Accepted-GitHub-Permissions` header into the agent's journal.
* 2026-12-12 (P3 step 3d-6c): **deployed, and the first apply by the agent.** After the fix of
  the App's permissions above, the agent planned `main` (`4f648e5`, "1 to forget"), commented
  the plan on #201; the owner's `/apply` got 👀, the check run `tofu-apply · l2` "Applied: 0
  added, 0 changed, 0 destroyed, 1 forgotten." (4 seconds), 🚀, and the next plan of `main`
  "No changes.". The apply's job peaked at 55.9 MiB, under its 300 MiB. The drift plan that ran
  at the start reported the unapplied change to `akasha-l2-drift` (`/fail`), as designed. The
  state was copied off AWS before and after the apply (B14). The runbook `ci-agent.md` gained
  the emergency path: apply from the laptop with the agent stopped.
* 2026-12-14 (P3 step 3d-6d, owner's choice): **the drift report reaches Discord.** The drift
  plan of 2026-12-13 caught the description of `k8s-net` changed by hand, but Discord showed
  only "received a failure signal": healthchecks.io leaves out of its Discord message a body
  that holds ```` ``` ```` (`hc/integrations/slack/transport.py`, VERIFIED), and the report
  reused the check run's Markdown fences. The drift report now drops those fence lines; the
  check runs keep them. Options: the fix, or Discord as a bare signal with the details in the
  check's events on healthchecks.io.
* 2026-12-12 (P3 step 3d-6d, owner's choices): **the rulesets.** `main` (id 27051489) requires
  `tofu-plan · l2` from the App (`integration_id` 6134469) beside `lint` (15368); "strict" is
  kept on, as since ADR-0025: a pull request is merged up to date with `main`, and the plan
  that is applied is still the one of `main` after the merge. A new ruleset `branches` (id
  29358318) restricts creations, updates and deletions on every branch but `main` and
  `renovate/**`, bypassed always by the organisation's admins (the owner's pushes print
  "Bypassed rule violations"; GitHub's deletion of a merged branch passes too). Read back from
  the API: the rules of `feat/x` and `docs/y` hold the three, those of `renovate/x` none; the
  ten open pull requests of Renovate stayed mergeable.
* 2026-12-14 (P3 step 3d-6d): **the Confirmation, on the lab.**
  * A pull request that does not change L2 merges with `tofu-plan · l2` skipped (#202, #206).
  * With the agent stopped, `lint` green and a commit status `tofu-plan · l2` set by the
    owner, a pull request stayed `BLOCKED`; the agent's skipped check made it `CLEAN` (#204,
    closed unmerged). A check run of that name from another App was not tried: the ruleset
    names the App's `integration_id`.
  * On #203 (the descriptions of `k8s-net` and `k8s-router`): `/apply` with another commit and
    with another plan ID was refused with a reply; an edited comment and the right command on
    an older pull request (#201) got no reaction; the right command applied "0 added, 2
    changed, 0 destroyed", then "No changes.". `/apply` from another user, older than the plan,
    after 24 hours or deleted, and a plan made stale by a state change, rest on the unit tests
    (owner's choice).
  * A drift made by hand (the description of `k8s-net`, from the bastion as the admin) pinged
    `/fail` at the next 03:00 with `~ openstack_networking_network_v2.k8s`; after the fix
    above, `/apply` of `main` on #206 undid it ("0 added, 1 changed"), and the drift plan of the
    restarted agent pinged the check up again ("No change at main dc58c86698f4.").
  * Memory (A25): the two applies 56.9 and 57.9 MiB; the plans of `main` and the drift plans
    64–65 MiB, but 138.3 MiB for the first job after a night idle (INFERRED: the page cache
    counted in the unit's peak); all under `MemoryMax=300M`.
  * Not tried: Renovate pushing outside `renovate/**` (the ruleset's rules read back above).
* 2026-12-18 (open question B27, owner's choice): **the agent outlives the stop of an apply.**
  `akasha-agent.service` had `TimeoutStopSec=90`, while the apply it stops may take 300 s to end
  its calls: systemd killed the agent first. The apply itself was not cut (its own unit keeps its
  300 s, and a new agent waits for it before anything else; VERIFIED with systemd on the laptop,
  a stand-in agent and job), but its Keystone and OpenBao tokens were left to expire.
  * Options: 420 s (the apply's 300, two revocations of 30 s at most, a margin) · 90 s and the
    runbook's rule · let the apply run to its end before stopping. Chosen: 420 s. It is a
    maximum: without a job the agent still stops at once. A unit test ties it to `STOP_SECONDS`.
  * Looser than the industry's practice, which lets the job end: GitLab Runner documents
    `TimeoutStopSec=7200` with `SIGQUIT`; HCP Terraform's agent and Atlantis wait for the
    operations under way. Here that would hold a stop for up to 45 minutes, and a reboot of the
    runner would interrupt the apply's own unit all the same.
  * Not covered: a power cut, or `insa` shutting down by itself (`libvirt-guests` waits 300 s for
    a guest by default): `tofu force-unlock`, as the runbook says.
  * **An interrupted apply keeps its log.** The agent removed `apply.log` with the job's state
    directory when it was stopped during an apply; it now copies it to `plans/<unit>/` first, and
    does so at its start for an apply left by a killed agent.
