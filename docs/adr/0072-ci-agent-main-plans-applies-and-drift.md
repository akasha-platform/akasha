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
  blocked. "Strict" stays off: the plan that is applied is the one made after the merge.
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
