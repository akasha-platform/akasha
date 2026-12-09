# The runner's access to the state's bucket (IAM Roles Anywhere)

Design: [ADR-0070](../adr/0070-runner-identities-approle-and-roles-anywhere.md). AWS trusts a
client certificate that OpenBao's intermediate CA signs for the runner (`CN=akasha-runner-aws`,
one day, renewed every 6 hours on the runner), and exchanges it for temporary credentials of one
of two IAM roles, each through its own profile (AWS binds a role to one profile only):

| Profile | Role | Session | May |
|---|---|---|---|
| `akasha-runner-pr` | `akasha-runner-state-pr` | 15 minutes | list the bucket, read the L2 and L3 states |
| `akasha-runner-main` | `akasha-runner-state` | 1 hour | read and write both states and their locks |

Only the agent (root on the runner) holds the certificate's key; a job gets the temporary
credentials of its profile. Nothing here is a long-lived AWS key.

The ARNs carry the account ID: they live in `~/akasha-private/runner_aws.yml` and every output
meant to be pasted goes through `m`, which masks the account and the bucket. Run on the laptop,
in bash, with the pinned AWS CLI (`mise exec -- aws …` or a mise-activated shell).

## 1. As `akasha-admin`

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)"
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'   # browser: akasha-admin + MFA
export AWS_PROFILE=akasha-admin AWS_REGION=eu-west-3
. ~/akasha-private/aws-ci-state.env                           # BUCKET, ACCOUNT, KEY_L2, KEY_L3
m() { sed "s/$ACCOUNT/<account>/g; s/$BUCKET/<bucket>/g"; }
w=$(umask 077; mktemp -d)
aws sts get-caller-identity --query Arn --output text | m    # …:user/akasha-admin
```

## 2. Trust anchor: the lab's intermediate CA

The intermediate, not the root: a future intermediate is not trusted until it is added (the
anchor's second certificate slot is kept for that rollover).

```bash
python3 - "$w/ta.json" <<'EOF'
import json, sys
pem = open("infra/pki/akasha-intermediate-ca.crt", encoding="ascii").read()
json.dump({"name": "akasha-lab-intermediate", "enabled": True,
           "source": {"sourceType": "CERTIFICATE_BUNDLE", "sourceData": {"x509CertificateData": pem}}},
          open(sys.argv[1], "w"))
EOF
TA=$(aws rolesanywhere create-trust-anchor --cli-input-json "file://$w/ta.json" --query trustAnchor.trustAnchorArn --output text)
echo "$TA" | m                                                # arn:aws:rolesanywhere:eu-west-3:<account>:trust-anchor/…
```

## 3. The roles `akasha-runner-state` and `akasha-runner-state-pr`

Both trust policies accept only sessions from that trust anchor, for a certificate named
`akasha-runner-aws` and issued by `akasha Intermediate CA`. `akasha-runner-state` may read and
write the states and their locks, as `akasha-ci-state` (runbook
[aws-ci-state.md](aws-ci-state.md)), without `DeleteObjectVersion`; `akasha-runner-state-pr` may
only list the bucket and read the states: a plan of a pull request runs with `-lock=false`
(ADR-0068).

```bash
cat > "$w/trust.json" <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
 "Principal":{"Service":"rolesanywhere.amazonaws.com"},
 "Action":["sts:AssumeRole","sts:TagSession","sts:SetSourceIdentity"],
 "Condition":{"ArnEquals":{"aws:SourceArn":"$TA"},
  "StringEquals":{"aws:PrincipalTag/x509Subject/CN":"akasha-runner-aws",
                  "aws:PrincipalTag/x509Issuer/CN":"akasha Intermediate CA"}}}]}
EOF
cat > "$w/state.json" <<EOF
{"Version":"2012-10-17","Statement":[
 {"Sid":"ListBucket","Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::$BUCKET"},
 {"Sid":"States","Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],
  "Resource":["arn:aws:s3:::$BUCKET/$KEY_L2","arn:aws:s3:::$BUCKET/$KEY_L3"]},
 {"Sid":"Locks","Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject"],
  "Resource":["arn:aws:s3:::$BUCKET/$KEY_L2.tflock","arn:aws:s3:::$BUCKET/$KEY_L3.tflock"]}]}
EOF
ROLE=$(aws iam create-role --role-name akasha-runner-state --max-session-duration 3600 \
  --description "CI agent on the runner: the L2/L3 states (ADR-0070)" \
  --assume-role-policy-document "file://$w/trust.json" --query Role.Arn --output text)
aws iam put-role-policy --role-name akasha-runner-state --policy-name akasha-runner-state \
  --policy-document "file://$w/state.json"
echo "$ROLE" | m                                              # arn:aws:iam::<account>:role/akasha-runner-state
cat > "$w/state-read.json" <<EOF
{"Version":"2012-10-17","Statement":[
 {"Sid":"ListBucket","Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::$BUCKET"},
 {"Sid":"States","Effect":"Allow","Action":"s3:GetObject",
  "Resource":["arn:aws:s3:::$BUCKET/$KEY_L2","arn:aws:s3:::$BUCKET/$KEY_L3"]}]}
EOF
ROLE_PR=$(aws iam create-role --role-name akasha-runner-state-pr --max-session-duration 3600 \
  --description "CI agent on the runner: read the L2/L3 states for pull requests (ADR-0070)" \
  --assume-role-policy-document "file://$w/trust.json" --query Role.Arn --output text)
aws iam put-role-policy --role-name akasha-runner-state-pr --policy-name akasha-runner-state-pr \
  --policy-document "file://$w/state-read.json"
echo "$ROLE_PR" | m                                           # arn:aws:iam::<account>:role/akasha-runner-state-pr
```

## 4. The two profiles

```bash
sleep 10   # IAM spreads the new roles
PR=$(aws rolesanywhere create-profile --name akasha-runner-pr --role-arns "$ROLE_PR" --duration-seconds 900 \
  --enabled --query profile.profileArn --output text)
MAIN=$(aws rolesanywhere create-profile --name akasha-runner-main --role-arns "$ROLE" --duration-seconds 3600 \
  --enabled --query profile.profileArn --output text)
printf '%s\n%s\n' "$PR" "$MAIN" | m
```

## 5. The private file for Ansible, then sign out

```bash
(umask 077; printf 'runner_aws_trust_anchor_arn: %s\nrunner_aws_role_pr_arn: %s\nrunner_aws_role_main_arn: %s\nrunner_aws_profile_pr_arn: %s\nrunner_aws_profile_main_arn: %s\nrunner_aws_bucket: %s\n' \
  "$TA" "$ROLE_PR" "$ROLE" "$PR" "$MAIN" "$BUCKET" > ~/akasha-private/runner_aws.yml)
m < ~/akasha-private/runner_aws.yml; ls -l ~/akasha-private/runner_aws.yml | cut -d' ' -f1   # -rw-------
aws rolesanywhere list-trust-anchors --query 'trustAnchors[].[name,enabled]' --output text   # akasha-lab-intermediate True
aws rolesanywhere list-profiles --query 'profiles[].[name,enabled,durationSeconds]' --output text
for r in akasha-runner-state akasha-runner-state-pr; do               # main may write; pr may only read
  printf '%s: ' "$r"; aws iam get-role-policy --role-name "$r" --policy-name "$r" --query 'PolicyDocument.Statement[].Action' --output json | tr -d ' \n'; echo
done
rm -rf "$w"; aws logout --profile akasha-admin; unset AWS_PROFILE TA ROLE ROLE_PR PR MAIN
```

Then back up `~/akasha-private` with restic (runbook [backups.md](backups.md)).

## 6. On the runner

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/runner.yml --tags aws --check --diff -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/runner_aws.yml"
uv run --locked ansible-playbook playbooks/runner.yml --tags aws -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/runner_aws.yml"
cd ../..
ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-aws-check' 2>&1 \
  | sed -E 's/[0-9]{12}/<account>/g'                       # ... == all checks passed
```

The role installs `aws_signing_helper` (pinned by AWS's published SHA-256), the timer
`akasha-runner-aws-cert.timer` and runs one renewal; the key and the certificate are in
`/etc/akasha/runner-aws/current/` (a symlink to the newest `pair-<time>`). The check takes and
releases the L2 lock (as OpenTofu writes it, ID `akasha-runner-aws-check`): never run it while an
L2 plan or apply runs. If it stops in between, release the lock from the laptop's L2 session
(runbook [opentofu-l2.md](opentofu-l2.md)): `tofu force-unlock akasha-runner-aws-check`.

**A certificate of the lab's CA with another name is refused.** In the OpenBao session of
runbook [openbao-pki.md](openbao-pki.md) (tunnel and admin token), a five-minute server
certificate goes to the runner's check through a pipe:

```bash
BAO_TOKEN="$VAULT_TOKEN" bao write -format=json pki/issue/server common_name=aws-test.akasha.internal ttl=5m \
  | ssh -o LogLevel=error debian@10.10.0.13 'sudo /usr/local/sbin/akasha-runner-aws-check foreign' 2>&1 \
  | sed -E 's/[0-9]{12}/<account>/g'                       # PASS AWS refuses a certificate of the lab's CA with another name
```

## Check and failure modes

* `ssh -o LogLevel=error debian@10.10.0.13 'systemctl list-timers akasha-runner-aws-cert.timer --no-pager; sudo openssl x509 -in /etc/akasha/runner-aws/current/cert.pem -noout -enddate'`:
  the next renewal within 6 hours, an expiry within a day.
* **Renewal fails** (`journalctl -u akasha-runner-aws-cert`): OpenBao sealed or unreachable, or
  the AppRole's secret ID gone. The service tries again every 5 minutes; the previous
  certificate stays until it expires (a day). Fix the cause; `sudo systemctl start
  akasha-runner-aws-cert` renews at once.
* **Cut AWS access at once** (a compromised runner), as `akasha-admin`:
  `aws rolesanywhere disable-profile --profile-id <id>` for both profiles, or
  `aws rolesanywhere disable-trust-anchor --trust-anchor-id <id>`. Sessions already issued
  last until their end (15 minutes or 1 hour); revoking them needs a deny on the role
  (`aws:TokenIssueTime`).

## Roll back

After the owner confirms. First the runner (the timer would otherwise keep asking OpenBao):

```bash
ssh -o LogLevel=error debian@10.10.0.13 'sudo systemctl disable --now akasha-runner-aws-cert.timer \
  && sudo rm -rf /etc/akasha/runner-aws /etc/systemd/system/akasha-runner-aws-cert.timer \
     /etc/systemd/system/akasha-runner-aws-cert.service /usr/local/sbin/akasha-runner-aws-cert \
     /usr/local/sbin/akasha-runner-aws-check /usr/local/bin/aws_signing_helper && sudo systemctl daemon-reload'
```

Then AWS, as `akasha-admin` (step 1's session; the IDs are the ARNs' last part):

```bash
for p in $(aws rolesanywhere list-profiles --query "profiles[?starts_with(name,'akasha-runner-')].profileId" --output text); do
  aws rolesanywhere delete-profile --profile-id "$p"; done
aws rolesanywhere delete-trust-anchor --trust-anchor-id "$(aws rolesanywhere list-trust-anchors \
  --query "trustAnchors[?name=='akasha-lab-intermediate'].trustAnchorId" --output text)"
for r in akasha-runner-state akasha-runner-state-pr; do
  aws iam delete-role-policy --role-name "$r" --policy-name "$r"; aws iam delete-role --role-name "$r"; done
```

Last, remove the role `aws-runner` and its path in `runner-agent` from the `openbao` stack and
apply.
