# The CI agent: plans of pull requests, plans and applies of `main`

Design: [ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0070](../adr/0070-runner-identities-approle-and-roles-anywhere.md),
[ADR-0071](../adr/0071-ci-agent-pull-request-plans.md),
[ADR-0072](../adr/0072-ci-agent-main-plans-applies-and-drift.md). Code: [infra/agent](../../infra/agent/README.md).
Managed by the Ansible role `runner_agent` (`infra/ansible/playbooks/runner.yml`, tag `agent`).

`akasha-agent.service` runs on the runner (`10.10.0.13`) as root. Every 60 seconds it lists the
open pull requests of `akasha-platform/akasha` as the GitHub App `akasha-ci-agent`; a pull
request that changes `infra/opentofu/live/l2-openstack-resources/` gets a plan of its head
commit:

* the owner's, at once;
* Renovate's, once the owner comments `/plan <sha>` with the full 40-hex SHA of the head commit
  (copy it from the pull request's Commits tab; a new commit needs a new `/plan`; never edit
  the comment);
* a fork's or anyone else's, never.

A pull request that does not change it gets a check run `tofu-plan · l2` "skipped" (ADR-0072),
so that the check can be required on every pull request.

The plan runs in a transient unit `akasha-job-*` (dynamic user, IP allow-list, secrets as
credentials) and ends as the check run `tofu-plan · l2` on the commit: counts and resource
addresses. The full text and logs stay on the runner in `/var/lib/akasha-agent/plans/<unit>/`
(root-only, the newest 100). Once the unit stops, the agent revokes the job's Keystone and
OpenBao tokens (the AWS session expires: 15 minutes, an hour for an apply); a failure shows in
the journal as `revoking the job's … token failed`. Its own token replaced by a new login is
revoked at the start of the next cycle (`revoking the agent's earlier token failed`). A killed
agent revokes nothing: the tokens expire. After each cycle and each job the agent
pings the healthchecks.io check `akasha-runner-agent`, or its `/fail` with the error.

| Check run | Meaning | What to do |
|---|---|---|
| `No changes.` / `Plan: …` (success) | the plan | read it; the full text is on the runner |
| `tofu init failed` / `tofu plan failed` (failure) | the code fails | `init.log` or `plan.log` on the runner |
| `Agent error` (failure) | OpenBao, AWS, GitHub or Keystone failed | the journal; retried after 10 minutes |
| `Interrupted` (failure) | the agent stopped during the plan | none: planned again |
| `Not changed` (skipped) | the pull request does not change L2 | none |
| none, Renovate's pull request | waiting for `/plan` | read the diff, then `/plan <sha>` |

## Alert: `akasha-runner-agent` is down

- **Symptom:** Discord: "akasha-runner-agent is DOWN" (no ping for 30 minutes), or "failed"
  (a cycle failed: the ping's body names the error).
- **Impact:** pull requests get no plan. Nothing else depends on the agent: merging is not
  blocked (no required check before step 3d-6).
- **Diagnosis:** the lab is up? (`lab-health.sh`). Then:

  ```bash
  ssh -o LogLevel=error debian@10.10.0.13 'systemctl status akasha-agent --no-pager -n 0; journalctl -u akasha-agent -n 30 -o cat --no-pager'
  ```

  Typical causes: OpenBao sealed after a restart of the lab (`token role … refused`, `login
  refused`: unseal, runbook [core.md](core.md)); the AppRole's secret ID expired (runbook
  [runner.md](runner.md)); the AWS certificate not renewed (runbook [aws-runner.md](aws-runner.md));
  GitHub unreachable.
- **Mitigation:** fix the cause; the agent retries by itself (`Restart=always`, each cycle).
- **Escalation:** none: plan by hand on the laptop (runbook [opentofu-l2.md](opentofu-l2.md)).

The runner off with the lab (night) is "down" too: pause the check before stopping the lab.

## Alert: `akasha-l2-drift` failed or is down

- **Symptom:** Discord: "akasha-l2-drift is DOWN". The check's last ping on healthchecks.io
  tells which case it is: a `/fail` whose body lists what differs (resource addresses, never
  values) or names the failed step, or no ping for a day and two hours (the drift plan did not
  run). Discord shows that body's first 1000 characters as "Last Ping Body"; it notifies a
  change of state only, so a drift that stays sends no new message.
- **Impact:** none by itself: the drift plan never applies. It means that OpenStack differs
  from `main` (a change by hand in Horizon or the CLI, a merge not applied yet, a resource
  deleted), or that the plan of `main` cannot run.
- **Diagnosis:** the full plan is on the runner (the path is in the ping's body):

  ```bash
  ssh -o LogLevel=error debian@10.10.0.13 'sudo cat /var/lib/akasha-agent/plans/<unit>/plan.txt'
  ```

  No ping at all: the agent's journal (`journalctl -u akasha-agent | grep drift`).
- **Mitigation:** a change made by hand on purpose goes into the code (a pull request), then
  `/apply`; an unwanted one is undone by applying `main` (the plan of `main` shows it; comment
  `/plan <main's head SHA>` on the last merged pull request if no plan waits). The next night's
  plan with no change pings the check up again.
- **Escalation:** none.

## Once: the checks and the private file

In the healthchecks.io project of ADR-0060: **Add Check**, name `akasha-runner-agent`, period
**5 minutes**, grace **25 minutes** (a job and a provider download may take 23 minutes without
a ping), the Discord integration on. Then, on the laptop, the ping URL goes straight into the
private file, read without echo; never paste it in a chat:

```bash
f=~/akasha-private/runner_agent.yml; test ! -e "$f" && (umask 077
  read -rs -p 'Ping URL of akasha-runner-agent: ' hc; echo
  printf 'runner_agent_healthchecks_url: %s\n' "$hc" > "$f") && grep -c '^runner_agent_healthchecks_url: https://hc-ping[.]com/' "$f"   # 1
```

The drift plan's check (step 3d-6c): **Add Check**, name `akasha-l2-drift`, period **1 day**,
grace **2 hours**, the Discord integration on; its ping URL into the same file:

```bash
f=~/akasha-private/runner_agent.yml; ! grep -q '^runner_agent_drift_url:' "$f" && (umask 077
  read -rs -p 'Ping URL of akasha-l2-drift: ' hc; echo
  printf 'runner_agent_drift_url: %s\n' "$hc" >> "$f") && grep -c '^runner_agent_drift_url: https://hc-ping[.]com/' "$f"   # 1
```

Then back up the laptop (runbook `backups.md`, "Back up").

## Install or change it

From the laptop's checkout of `main`, pulled and unmodified under `infra/agent` (the role
refuses anything else: what runs is what was reviewed). Needs the runner's earlier tags
(`approle`, `aws`, `github`, `tofu`) and the AppRole's secret ID (runbook [runner.md](runner.md)).
`runner_aws.yml` is passed too: Ansible validates the arguments of every role of the playbook,
whatever the tags, and `runner_tofu` needs the bucket's name.

```bash
git switch main && git pull --ff-only
cd infra/ansible
uv run --locked ansible-playbook playbooks/runner.yml --tags agent --check --diff -e "@$HOME/akasha-private/runner_aws.yml" -e "@$HOME/akasha-private/runner_agent.yml"
uv run --locked ansible-playbook playbooks/runner.yml --tags agent -e "@$HOME/akasha-private/runner_aws.yml" -e "@$HOME/akasha-private/runner_agent.yml"   # a second run: changed=0
cd ../..
```

The real run copies the code (`/usr/local/lib/akasha-agent`, the commit in `COMMIT`), restarts
the agent when the code, its configuration or its unit changed (a job in progress ends as
"Interrupted" and is planned again), probes a job's sandbox, then waits two cycles and checks
the journal.

## Check

```bash
ssh -o LogLevel=error debian@10.10.0.13 'cat /usr/local/lib/akasha-agent/COMMIT; systemctl is-active akasha-agent; sudo /usr/local/sbin/akasha-agent-probe'
# main's commit; active; control-github=open; openbao=open keystone=open,
# github/internet/router-dns-tcp=timeout (the unit's IP firewall drops them; denied for UDP),
# core-ssh/horizon not open, the private directories denied, six credentials, state=writable
```

healthchecks.io shows the check "up" with a ping every minute.

The revocations (B26, ADR-0070), in OpenBao's audit log on `core`, after a job; tokens are
HMACs there, and only the time, the token's policies and the error are printed:

```bash
ssh -o LogLevel=error debian@10.10.0.12 'sudo grep -F "auth/token/revoke-self" /srv/openbao/audit/audit.log' | python3 -Ic 'import sys,json
for l in sys.stdin:
    e=json.loads(l); r=e.get("request") or {}
    if r.get("path")=="auth/token/revoke-self" and r.get("remote_address")!="127.0.0.1":
        print(e["time"][:19], e["type"], ",".join((e.get("auth") or {}).get("policies") or []), e.get("error") or "ok")' | tail -12
# a job's token: tofu-l2-state,token-revoke-self ok, when its check run completes;
# the agent's earlier token: default,runner-agent ok, about once an hour
# (the AWS certificate timer's, every 6 hours, has the same policies)
```

## Plans

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo ls -t /var/lib/akasha-agent/plans | head'
ssh -o LogLevel=error debian@10.10.0.13 'sudo cat /var/lib/akasha-agent/plans/<unit>/plan.txt'   # tofu show: sensitive values hidden
```

A plan is kept without `plan.json` (values in clear). A commit is planned once: push a new
commit to plan again; an `Agent error` is retried by itself.

## `main`: plans and `/apply` (ADR-0072)

When `main`'s head changes, and after an apply or a `/plan`, the agent plans it with the state
locked and reports `tofu-plan · l2` on the commit. A plan with changes is kept on the runner
(`/var/lib/akasha-agent/plans/main/l2.tfplan`, only the latest) and commented on the merged
pull request with its summary and the exact command. To apply it, read the plan, then comment
on that pull request, as yourself, a new comment holding only:

```text
/apply <the 40-hex SHA> <the 12-hex plan ID>
```

copied from the agent's comment: the plan ID is the start of the plan file's SHA-256, so that an
`/apply` names the plan read, not only the commit (a restart or a `/plan` plans the same commit
again, maybe with another result). It is applied once, only if the SHA is the planned commit
and still `main`'s head, the plan ID is the latest plan's, the plan is under 24 hours old and
unchanged on the runner, and the comment is newer than the plan, never edited and still there
just before the apply. Reactions: 👀 seen, 🚀 applied, 👎 refused or
failed (a refusal also gets a reply with the reason). The result is the check run
`tofu-apply · l2` on the commit; the log stays on the runner (`plans/<unit>/apply.log`). A
failed apply is never retried: the agent plans `main` again and comments the new plan.
`/plan <main's head SHA>` on that pull request plans again (an expired plan). A restart of the
agent drops the waiting plan and plans `main` again: comment `/apply` on the new plan.

Never stop or redeploy the agent during an apply (the journal says `applying`); the role
`runner_agent` refuses to deploy while a unit `akasha-job-*-apply-*` runs. A stop of the agent,
or the apply's 45 minutes reached, sends OpenTofu its interrupt (SIGINT): it ends the calls
under way, writes the state and releases the lock, within 5 minutes; then the unit is killed.
The agent waits for it (`systemctl stop` may take up to 7 minutes), revokes the job's tokens and
keeps `apply.log`, which says what was changed; the check run stays "in progress" until the
agent starts again, then says `Interrupted`.
A crash or a kill of the runner during an apply can leave resources half made and the state's
lock in S3: the next plan of `main` fails on the lock (`Error acquiring the state lock`, with
its ID). From the laptop's L2 session (runbook [opentofu-l2.md](opentofu-l2.md)), once sure
that no apply runs: `BAO_TOKEN=$L2_TOKEN tofu force-unlock <lock ID>`. A failed plan of `main`
is tried again every 10 minutes: read the next one with care.

| Check run | Meaning | What to do |
|---|---|---|
| `tofu-apply · l2` `Applied: …` (success) | applied | the next plan of `main` should show no change |
| `tofu-apply · l2` `tofu apply failed` | OpenTofu failed, maybe half-way | `apply.log`; read the new plan |
| `tofu-apply · l2` `Agent error` | OpenBao, AWS, GitHub or Keystone failed | the journal; not retried |

## The nightly drift plan (ADR-0072)

At 03:00 Paris time (`runner_agent_drift_time`, `runner_agent_drift_timezone`), and once after a
start past that hour, the agent plans `main`'s head like a pull request: no lock, the pull
requests' credentials (`tofu-pr`, `runner-pr`: the state read-only), a Keystone token revoked
after the job (the project admin's, as for an apply: OpenStack has no read-only role that can
plan L2; the job's fixed script holds no apply). It never applies
and reports no check run. No change pings `akasha-l2-drift`; a change or a failure of tofu pings
its `/fail` with the summary, every night until it is gone (Discord only hears of the changes of
state). An error of the agent (OpenBao, AWS, GitHub) is tried again after 10 minutes without a
ping. The plan is kept like the others (`plans/akasha-job-l2-drift-*`).

## The rulesets (ADR-0025, ADR-0072)

| Ruleset | Refs | Rules | Bypass |
|---|---|---|---|
| `main` (27051489) | `main` | pull request, signed commits, linear history, no force push or deletion; checks `lint` (GitHub Actions, 15368) and `tofu-plan · l2` (the App, 6134469), up to date with `main` | none |
| `branches` (29358318) | every branch but `main` and `renovate/**` | no creation, update or deletion | organisation admins, always |
| `release tags` (27051490) | `refs/tags/v*` | no deletion, update or force push | none |

* **The lab off is a merge freeze.** `tofu-plan · l2` comes from the agent only, even for a
  pull request that does not change L2: while the runner is off, every pull request waits. A
  commit status of that name does not count (another source than the App).
* A fork's pull request that changes L2 is never planned, so it never merges.
* The owner pushes other branches as an admin ("Bypassed rule violations" in the push's
  output); anyone else, and Renovate outside `renovate/**`, is refused.
* Emergency (ADR-0025): set the ruleset's enforcement to `disabled`, fix, enable it again; the
  change stays in the ruleset's history.

```bash
gh api repos/akasha-platform/akasha/rulesets --jq '.[] | [.id, .name, .enforcement] | @tsv'
gh api repos/akasha-platform/akasha/rules/branches/<branch> --jq '.[].type'   # the rules that apply to a branch
```

## Emergency: apply from the laptop

Only when the agent cannot apply (the runner, GitHub or the agent broken) and the change cannot
wait, or to repair what a broken apply left. What is applied is still `main`'s head (ADR-0068):
a fix goes through a pull request first, even if it is merged before its plan is read here.

1. Pause the check `akasha-runner-agent` on healthchecks.io (and `akasha-l2-drift` if the
   repair may last past 03:00).
2. Make sure no apply runs, then stop the agent:

```bash
ssh -o LogLevel=error debian@10.10.0.13 'systemctl list-units --no-legend "akasha-job-*"; sudo systemctl stop akasha-agent; systemctl is-active akasha-agent'
# no unit listed (or wait until the apply ends); then: inactive
```

   The state's lock would keep the two writers apart, but the agent's waiting plan would be
   stale after the laptop's apply, and its nightly drift plan would run beside it.
3. From an unmodified checkout of `main`, pulled: the L2 session of runbook
   [opentofu-l2.md](opentofu-l2.md) ("The stack", "Every session"), its `tofu plan -out`, read
   the plan, `tofu apply` of that file. A lock left by a killed apply: `force-unlock` above.
4. The off-AWS copy of the state (runbook [opentofu-l2.md](opentofu-l2.md), B14).
5. Start the agent again; it plans `main`'s head, which should show no change:

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo systemctl start akasha-agent; sleep 90; sudo journalctl -o cat -u akasha-agent --since -2min | grep -E "main |error"'
# main <sha> l2: planning, then: main <sha> l2: No changes.
```

6. Resume the checks on healthchecks.io.

## Turn it off

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo systemctl disable --now akasha-agent'
```

Pause the check on healthchecks.io first. A job in progress is stopped and its Keystone token
revoked. Removing it entirely: also delete `/etc/systemd/system/akasha-agent.service`,
`/usr/local/lib/akasha-agent`, `/usr/local/sbin/akasha-agent-probe`,
`/etc/akasha/runner-agent/{agent.json,healthchecks-url}`, `/var/lib/akasha-agent/{work,plans}`,
then `systemctl daemon-reload`, and the check on healthchecks.io.
