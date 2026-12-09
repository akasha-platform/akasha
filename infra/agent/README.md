# The CI agent (`akasha_agent`)

Design: [ADR-0068](../../docs/adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0070](../../docs/adr/0070-runner-identities-approle-and-roles-anywhere.md),
[ADR-0071](../../docs/adr/0071-ci-agent-pull-request-plans.md). A Python program with the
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

After each cycle it pings healthchecks.io, or its `/fail` with the error.

Tests: `uv run --no-project --python 3.13 python -m unittest discover -s infra/agent/tests -t
infra/agent` (the pre-commit hook `agent-tests`, Python 3.13 as on the runner).
