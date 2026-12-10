# The CI agent: plans of pull requests

Design: [ADR-0068](../adr/0068-ci-pull-based-tofu-agent.md),
[ADR-0070](../adr/0070-runner-identities-approle-and-roles-anywhere.md),
[ADR-0071](../adr/0071-ci-agent-pull-request-plans.md). Code: [infra/agent](../../infra/agent/README.md).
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
(root-only, the newest 100). After each cycle and each job the agent pings the healthchecks.io
check `akasha-runner-agent`, or its `/fail` with the error.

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

## Once: the check and the private file

In the healthchecks.io project of ADR-0060: **Add Check**, name `akasha-runner-agent`, period
**5 minutes**, grace **25 minutes** (a job and a provider download may take 23 minutes without
a ping), the Discord integration on. Then, on the laptop, the ping URL goes straight into the
private file, read without echo; never paste it in a chat:

```bash
f=~/akasha-private/runner_agent.yml; test ! -e "$f" && (umask 077
  read -rs -p 'Ping URL of akasha-runner-agent: ' hc; echo
  printf 'runner_agent_healthchecks_url: %s\n' "$hc" > "$f") && grep -c '^runner_agent_healthchecks_url: https://hc-ping[.]com/' "$f"   # 1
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

## Plans

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo ls -t /var/lib/akasha-agent/plans | head'
ssh -o LogLevel=error debian@10.10.0.13 'sudo cat /var/lib/akasha-agent/plans/<unit>/plan.txt'   # tofu show: sensitive values hidden
```

A plan is kept without `plan.json` (values in clear). A commit is planned once: push a new
commit to plan again; an `Agent error` is retried by itself.

## Turn it off

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo systemctl disable --now akasha-agent'
```

Pause the check on healthchecks.io first. A job in progress is stopped and its Keystone token
revoked. Removing it entirely: also delete `/etc/systemd/system/akasha-agent.service`,
`/usr/local/lib/akasha-agent`, `/usr/local/sbin/akasha-agent-probe`,
`/etc/akasha/runner-agent/{agent.json,healthchecks-url}`, `/var/lib/akasha-agent/{work,plans}`,
then `systemctl daemon-reload`, and the check on healthchecks.io.
