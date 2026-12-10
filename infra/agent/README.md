# The CI agent (`akasha_agent`)

Design: [ADR-0068](../../docs/adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0070](../../docs/adr/0070-runner-identities-approle-and-roles-anywhere.md),
[ADR-0071](../../docs/adr/0071-ci-agent-pull-request-plans.md),
[ADR-0072](../../docs/adr/0072-ci-agent-main-plans-applies-and-drift.md). A Python program with the
standard library only, run by systemd on the VM `runner` as root (`python3 -m akasha_agent
/etc/akasha/runner-agent/agent.json`; deployed by the role `runner_agent`, step 3d-5e).

Every `poll_seconds` it lists the open pull requests (a conditional request) and, for each
stack a pull request changes, decides whether its head commit gets a plan (`policy.py`): the
owner's pull requests by themselves, Renovate's after the owner's comment `/plan <sha>` (the
full 40-hex SHA of the head commit, never edited), forks and other authors never. A commit
that already has the App's check run `tofu-plan · <stack>` is skipped, so the check runs are
the agent's only record.

One job at a time (`main.py`, `job.py`):

1. a check run `tofu-plan · <stack>`, in progress;
2. the commit's tarball, unpacked under one root, without `..`, absolute paths or links leaving
   it;
3. the pull request's locked provider versions added to the mirror when missing (`tofu providers
   mirror`, signatures and checksums checked); a provider the mirror lacks altogether is refused;
4. the job's secrets, as files that systemd hands to the job (`LoadCredential`): a `tofu-pr`
   token for the state, a Keystone token from `tofu-l2`'s application credential (read with a
   one-use `tofu-main` token), a 15-minute read-only AWS session;
5. `tofu init`, `plan -lock=false -detailed-exitcode`, `show` in a transient unit: dynamic user,
   read-only system, private `/tmp`, `MemoryMax`, `RuntimeMaxSec`, `IPAddressAllow` the resolver
   stub, OpenBao, the API VIP and S3's ranges of the region;
6. the check run completed with counts and resource addresses only; the full plan and the logs
   copied (regular files only) to a root-only directory of the runner; the Keystone token revoked, the job's files
   removed.

`main` (ADR-0072), before the pull requests in each cycle: when its head changes (or after an
apply or a `/plan`), the same job with the state locked, a `tofu-main` token narrowed to the
state and a `runner-main` AWS session; a plan with changes is kept root-only with its SHA-256
and commented on the merged pull request. The owner's own `/apply <sha> <plan>` on that pull request
(`policy.main_command`, `policy.apply_refusal`) runs `tofu apply` of that plan file once, in the
same sandbox for up to `apply_runtime_max_sec`, with credentials of an hour taken after a new
AppRole login; the result is a check run `tofu-apply · <stack>` and reactions. A restart drops
the plan and plans `main` again.

Once a night (`drift_time` in `drift_timezone`), a drift plan of `main`'s head, as a pull
request's (no lock, read-only credentials), never applied: no change pings the healthchecks.io
check of `drift_url_file`, a change or a failure of tofu its `/fail` with the summary.

After each cycle, and every minute while a job runs, it pings healthchecks.io, or its `/fail`
with the error.

Tests: `uv run --no-project --python 3.13 python -m unittest discover -s infra/agent/tests -t
infra/agent` (the pre-commit hook `agent-tests`, Python 3.13 as on the runner).
