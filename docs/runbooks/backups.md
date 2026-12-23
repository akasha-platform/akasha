# Off-site backups: restic to AWS S3 with Object Lock

Design: [ADR-0048](../adr/0048-off-site-backups-restic-s3-object-lock.md). One AWS bucket in
`eu-west-3`, Object Lock in **compliance** mode with a 90-day default retention. One restic
repository per source, each with its own password:

| Repository | Source | Password (keyring service `akasha-restic`) | Step |
|---|---|---|---|
| `laptop` | `~/akasha-private` | `laptop` | 7e-1 |
| `core` | OpenBao's Raft snapshots, daily from `core` | `restic-password` on `core`, from `~/akasha-private/backup_core.yml` | 7e-2 |
| `mariadb` | the OpenStack database's full backups, daily from `os-ctl01` | `restic-password` on `os-ctl01`, from `~/akasha-private/backup_mariadb.yml` | P2 8b |
| `k3s` | the K3s cluster's etcd snapshots, twice a day from `k3s-server-1` | `restic-password` on `k3s-server-1`, from `~/akasha-private/backup_k3s.yml` | P4 4f-1 |

The bucket name is private: `~/akasha-private/aws-backup.env`, and on the same sheet of paper
as the repository password. Commands run on the laptop, from the repository, in bash. Every
output meant to be pasted goes through `mb`, which masks the account ID and the bucket names.

## Recovery needs (keep them off the laptop)

1. The console password of `akasha-backup` (in the owner's head or on paper) and its MFA
   device (the owner's phone). Undoing an attack (delete markers, overwrites) needs
   `akasha-admin`'s password and MFA too.
2. The paper sheet: the restic password of `laptop`, the bucket name and the account ID (an
   IAM user signs in with it).

With those, any machine with restic restores `~/akasha-private` (section "Restore").

## Once: bucket and IAM user (as `akasha-admin`)

```bash
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # browser: akasha-admin + MFA
export AWS_PROFILE=akasha-admin AWS_REGION=eu-west-3; . ~/akasha-private/aws-l0-state.env
f=~/akasha-private/aws-backup.env
[ -s "$f" ] || (umask 077; printf 'BACKUP_BUCKET=%s\n' "akasha-backup-$(openssl rand -hex 4)" > "$f")
. "$f"; mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
aws sts get-caller-identity --query Arn --output text 2>&1 | mb      # …:user/akasha-admin
w=$(umask 077; mktemp -d)

# The bucket, with Object Lock (which also turns versioning on). Compliance mode cannot be
# shortened or removed: no one, root included, deletes a locked version before 90 days.
aws s3api create-bucket --bucket "$BACKUP_BUCKET" --object-lock-enabled-for-bucket \
  --create-bucket-configuration LocationConstraint=eu-west-3 --query Location --output text 2>&1 | mb
aws s3api put-public-access-block --bucket "$BACKUP_BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true 2>&1 | mb
aws s3api put-bucket-ownership-controls --bucket "$BACKUP_BUCKET" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]' 2>&1 | mb
aws s3api put-bucket-encryption --bucket "$BACKUP_BUCKET" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}' 2>&1 | mb
aws s3api put-object-lock-configuration --bucket "$BACKUP_BUCKET" --object-lock-configuration \
  '{"ObjectLockEnabled":"Enabled","Rule":{"DefaultRetention":{"Mode":"COMPLIANCE","Days":90}}}' 2>&1 | mb
cat > "$w/tls-only.json" <<EOF
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny",
 "Principal":"*","Action":"s3:*",
 "Resource":["arn:aws:s3:::$BACKUP_BUCKET","arn:aws:s3:::$BACKUP_BUCKET/*"],
 "Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
EOF
aws s3api put-bucket-policy --bucket "$BACKUP_BUCKET" --policy "file://$w/tls-only.json" 2>&1 | mb
# Only restic's lock files are ever cleaned up: their old versions go once their lock has
# expired and they have been noncurrent for 7 days. Every version of the repository's data is
# kept, even deleted or overwritten, so that the admin can always recover it (ADR-0048).
cat > "$w/lifecycle.json" <<'EOF'
{"Rules":[
 {"ID":"locks-laptop","Status":"Enabled","Filter":{"Prefix":"laptop/locks/"},
  "NoncurrentVersionExpiration":{"NoncurrentDays":7},
  "Expiration":{"ExpiredObjectDeleteMarker":true}},
 {"ID":"abort-multipart","Status":"Enabled","Filter":{},
  "AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]}
EOF
aws s3api put-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" \
  --lifecycle-configuration "file://$w/lifecycle.json" 2>&1 | mb

# The user, append-only (restic's recommended model): read and add objects, delete restic's
# lock files only, read versions and retentions (checks). It never deletes data, a version, a
# retention, the lock or the bucket's configuration; forget/prune run as akasha-admin.
cat > "$w/backup.json" <<EOF
{"Version":"2012-10-17","Statement":[
 {"Sid":"Bucket","Effect":"Allow",
  "Action":["s3:ListBucket","s3:ListBucketVersions","s3:GetBucketLocation"],
  "Resource":"arn:aws:s3:::$BACKUP_BUCKET"},
 {"Sid":"Objects","Effect":"Allow",
  "Action":["s3:GetObject","s3:PutObject","s3:GetObjectRetention"],
  "Resource":"arn:aws:s3:::$BACKUP_BUCKET/*"},
 {"Sid":"LocksOnly","Effect":"Allow","Action":"s3:DeleteObject",
  "Resource":"arn:aws:s3:::$BACKUP_BUCKET/*/locks/*"},
 {"Sid":"NeverDestroyHistory","Effect":"Deny",
  "Action":["s3:DeleteObjectVersion","s3:PutObjectRetention","s3:PutObjectLegalHold",
            "s3:BypassGovernanceRetention","s3:PutBucketObjectLockConfiguration",
            "s3:PutLifecycleConfiguration","s3:PutBucketPolicy","s3:DeleteBucketPolicy",
            "s3:PutBucketVersioning","s3:DeleteBucket"],
  "Resource":["arn:aws:s3:::$BACKUP_BUCKET","arn:aws:s3:::$BACKUP_BUCKET/*"]}]}
EOF
aws iam create-policy --policy-name akasha-backup-repo --policy-document "file://$w/backup.json" \
  --query Policy.Arn --output text 2>&1 | mb
aws iam create-user --user-name akasha-backup --query User.Arn --output text 2>&1 | mb
aws iam attach-user-policy --user-name akasha-backup \
  --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-backup-repo" 2>&1 | mb
aws iam attach-user-policy --user-name akasha-backup \
  --policy-arn arn:aws:iam::aws:policy/SignInLocalDevelopmentAccess 2>&1 | mb
```

Console, as `akasha-admin`: `akasha-backup` → Security credentials → **Assign MFA device** (the
phone), then **Enable console access** with a custom password kept off the laptop, no reset.

Checks, still as `akasha-admin`:

```bash
aws s3api get-bucket-versioning --bucket "$BACKUP_BUCKET" 2>&1 | mb                # Enabled
aws s3api get-object-lock-configuration --bucket "$BACKUP_BUCKET" 2>&1 | mb        # COMPLIANCE, 90
aws iam list-attached-user-policies --user-name akasha-backup --query 'AttachedPolicies[].PolicyName' 2>&1 | mb
aws s3api get-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --query 'Rules[].ID' 2>&1 | mb
rm -rf "$w"; aws logout --profile akasha-admin; unset AWS_PROFILE
```

Nothing is locked yet: an empty bucket can still be deleted. **The point of no return is the
first upload** (`restic init`): from then on, every object stays at least 90 days.

## Once: the restic password and the repository

```bash
uv run --locked python infra/opentofu/scripts/tofu_passphrase.py --service akasha-restic --init laptop
# write it on paper, with the bucket name and the account ID (IAM users sign in with it):
#   grep BACKUP_BUCKET ~/akasha-private/aws-backup.env; grep ACCOUNT ~/akasha-private/aws-l0-state.env
# then: clear; printf '\e[3J'
uv run --locked python infra/opentofu/scripts/tofu_passphrase.py --service akasha-restic --verify laptop
```

## Every session (as `akasha-backup`)

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)" && set -o pipefail
aws login --profile akasha-backup --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # browser: akasha-backup + MFA
. ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
# Temporary credentials of the session, for restic (never printed). `aws login` renews them
# about every 15 minutes and restic does not: run `creds` again before each block.
creds() { eval "$(aws configure export-credentials --profile akasha-backup --region eu-west-3 --format env)"; }
export AWS_DEFAULT_REGION=eu-west-3
export RESTIC_REPOSITORY="s3:https://s3.eu-west-3.amazonaws.com/$BACKUP_BUCKET/laptop"
# restic runs this without a shell, from the current directory: absolute paths.
export RESTIC_PASSWORD_COMMAND="mise exec -C $PWD -- uv run --project $PWD --locked --quiet python $PWD/infra/opentofu/scripts/tofu_passphrase.py --service akasha-restic --plain laptop"
creds && restic init 2>&1 | mb                                   # once: "created restic repository"
```

## Back up (after every change in `~/akasha-private`)

```bash
creds && restic backup --host akasha-laptop ~/akasha-private 2>&1 | mb
creds && restic check 2>&1 | mb                                  # "no errors were found"
creds && restic snapshots 2>&1 | mb
```

A run interrupted by an expired session leaves a stale lock: `creds && restic unlock`.

End of session:
`aws logout --profile akasha-backup; unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN RESTIC_PASSWORD_COMMAND RESTIC_REPOSITORY`.

## Restore

```bash
t=$(umask 077; mktemp -d)
creds && restic restore latest --host akasha-laptop --target "$t" 2>&1 | mb
diff -r ~/akasha-private "$t$HOME/akasha-private" && echo "identical"     # a test restore
rm -rf "$t"
```

On a new machine:
1. Install the pinned toolchain (`mise install` in a checkout).
2. `aws login --profile akasha-backup` with the account ID from paper, the password and MFA.
3. The session block above, with `BACKUP_BUCKET` and `ACCOUNT` typed from paper, and
   `RESTIC_PASSWORD_COMMAND` **unset**: restic asks for the password. Type it from paper
   **without the spaces** between the groups (restic does not remove them).
4. Restore, then `tofu_passphrase.py --service akasha-restic --restore laptop`.

## Check the lock (once, then from time to time)

On a canary object of its own, never on the repository's files (a wrong lock would let the
admin's delete succeed). The canary stays 90 days, a few bytes.

```bash
k=lock-canary-$(date -u +%Y%m%d)
creds && printf 'canary\n' | aws s3 cp --only-show-errors - "s3://$BACKUP_BUCKET/$k" 2>&1 | mb
v=$(aws s3api list-object-versions --bucket "$BACKUP_BUCKET" --prefix "$k" --query 'Versions[0].VersionId' --output text 2>&1)
aws s3api get-object-retention --bucket "$BACKUP_BUCKET" --key "$k" --version-id "$v" 2>&1 | mb   # COMPLIANCE, +90 days
aws s3api delete-object --bucket "$BACKUP_BUCKET" --key "$k" --version-id "$v" 2>&1 | mb          # AccessDenied (policy)
aws s3api delete-object --bucket "$BACKUP_BUCKET" --key laptop/config 2>&1 | mb                   # AccessDenied (append-only)
# Only if get-object-retention showed COMPLIANCE: the admin is refused too.
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'
(unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
 aws s3api delete-object --profile akasha-admin --bucket "$BACKUP_BUCKET" --key "$k" --version-id "$v" 2>&1 | mb)  # AccessDenied (Object Lock)
aws logout --profile akasha-admin
```

## Retention

Keep every snapshot for now (a few hundred KB each). `akasha-backup` cannot run `forget` or
`prune` (append-only). When it is ever needed, run them as `akasha-admin` (export its
credentials the same way), with `--keep-within` rather than `--keep-last`: an attacker
holding `akasha-backup` could add garbage snapshots (restic docs, "Security considerations in
append-only mode"). Old versions are kept anyway: the lifecycle only cleans the repositories' `locks/`.

## Undo an attack (as `akasha-admin`)

`akasha-backup` can neither delete data nor delete a version, but it can overwrite an object
(the old version stays). To put back the data as it was before a date, copy the older
versions over the current ones (one key at a time):

```bash
aws s3api list-object-versions --bucket "$BACKUP_BUCKET" --prefix laptop/ \
  --query 'Versions[?LastModified<`2026-12-01`].[Key,VersionId,LastModified]' --output text | mb
aws s3api copy-object --bucket "$BACKUP_BUCKET" --key <key> \
  --copy-source "$BACKUP_BUCKET/<key>?versionId=<version>" 2>&1 | mb
```

Then `restic check --read-data`. Rehearsed: not yet (ADR-0048).

## core: OpenBao's daily backup (ADR-0049)

`akasha-openbao-backup.timer` runs `/usr/local/sbin/akasha-openbao-backup` every day at about
03:30 (UTC) on `core`:
1. it logs in with the AppRole `core-backup` from 127.0.0.1;
2. it saves a Raft snapshot (encrypted by OpenBao's barrier: useless without two shares);
3. restic sends it, append-only, with the access key of `akasha-backup-core`.

Role `openbao_backup` (`core.yml`, tag `backup`) installs it. Its private input is
`~/akasha-private/backup_core.yml`: the bucket name, the access key and the repository's
password. That file sits inside `~/akasha-private`, so the `laptop` repository holds the way
into the `core` repository.

### Once: the user `akasha-backup-core` (as `akasha-admin`)

Session of section "Once: bucket and IAM user" (login, `mb`, `w`), then:

```bash
printf '{"Version":"2012-10-17","Statement":[{"Sid":"Bucket","Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation"],"Resource":"arn:aws:s3:::%s"},{"Sid":"Objects","Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::%s/core/*"},{"Sid":"LocksOnly","Effect":"Allow","Action":"s3:DeleteObject","Resource":"arn:aws:s3:::%s/core/locks/*"},{"Sid":"NeverDestroyHistory","Effect":"Deny","Action":["s3:DeleteObjectVersion","s3:PutObjectRetention","s3:PutObjectLegalHold","s3:BypassGovernanceRetention","s3:PutBucketObjectLockConfiguration","s3:PutLifecycleConfiguration","s3:PutBucketPolicy","s3:DeleteBucketPolicy","s3:PutBucketVersioning","s3:DeleteBucket"],"Resource":["arn:aws:s3:::%s","arn:aws:s3:::%s/*"]}]}' "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" > "$w/core.json"
aws iam create-policy --policy-name akasha-backup-core-repo --policy-document "file://$w/core.json" --query Policy.Arn --output text 2>&1 | mb
aws iam create-user --user-name akasha-backup-core --query User.Arn --output text 2>&1 | mb
aws iam attach-user-policy --user-name akasha-backup-core --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-backup-core-repo" 2>&1 | mb
# The lifecycle cleans core's lock files too (the whole configuration is replaced).
printf '%s' '{"Rules":[{"ID":"locks-laptop","Status":"Enabled","Filter":{"Prefix":"laptop/locks/"},"NoncurrentVersionExpiration":{"NoncurrentDays":7},"Expiration":{"ExpiredObjectDeleteMarker":true}},{"ID":"locks-core","Status":"Enabled","Filter":{"Prefix":"core/locks/"},"NoncurrentVersionExpiration":{"NoncurrentDays":7},"Expiration":{"ExpiredObjectDeleteMarker":true}},{"ID":"abort-multipart","Status":"Enabled","Filter":{},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]}' > "$w/lifecycle.json"
aws s3api put-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --lifecycle-configuration "file://$w/lifecycle.json" 2>&1 | mb
# The access key and a random repository password go straight into the private file.
# Written to $f.new and moved only when the key came back; errors masked, the secret never shown.
f=~/akasha-private/backup_core.yml; test ! -e "$f" && (set -euo pipefail; umask 077
  aws iam create-access-key --user-name akasha-backup-core --query 'AccessKey.[AccessKeyId,SecretAccessKey]' \
    --output text 2> >(mb >&2) | { read -r id secret; [ -n "${secret:-}" ] || exit 1
    printf 'openbao_backup_bucket: %s\nopenbao_backup_aws_access_key_id: %s\nopenbao_backup_aws_secret_access_key: %s\nopenbao_backup_restic_password: %s\n' \
      "$BACKUP_BUCKET" "$id" "$secret" "$(openssl rand -hex 32)" > "$f.new"; }
  mv "$f.new" "$f") && grep -c '^openbao_backup_' "$f"   # 4
rm -rf "$w"; aws logout --profile akasha-admin; unset AWS_PROFILE
```

Then back up the laptop (section "Back up"): the new private file is in `~/akasha-private`.

### Once: the role, the identity, the repository

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/core.yml --tags backup -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/backup_core.yml"
# It stops at "approle-secret-id is missing". The AppRole itself comes from the stack openbao
# (approle.tf, runbook openbao-pki.md). Then, from the repository root:
P=~/akasha-private/openbao; AGE=$(mise which age)
"$AGE" -d -i $P/identity.age $P/admin-password.age | ssh -o BatchMode=yes debian@10.10.0.12 \
  'BAO_ADDR=http://127.0.0.1:8200 bao login -method=userpass -token-only -no-store username=admin password=- | sudo akasha-bao-approle'
. ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
ssh -o BatchMode=yes debian@10.10.0.12 'sudo bash -c "set -a; . /etc/akasha/backup/core.env; set +a; akasha-openbao-backup --init"' 2>&1 | mb   # point of no return
ssh -o BatchMode=yes debian@10.10.0.12 'sudo systemctl start akasha-openbao-backup; sudo journalctl -u akasha-openbao-backup -n 15 --no-pager' 2>&1 | mb
# The role again: its checks pass (timer, last run, newest snapshot younger than 48 h).
```

### Check

```bash
ssh debian@10.10.0.12 'systemctl list-timers akasha-openbao-backup.timer --no-pager; systemctl show -P Result akasha-openbao-backup.service' 2>&1 | mb
```

The role fails when the newest snapshot is older than 48 hours: OpenBao sealed (the login
fails), the network down, or the key revoked. `journalctl -u akasha-openbao-backup` says which.

### Restore OpenBao

From the laptop, with the session of `akasha-backup` (it may read `core/`) and the password
from `backup_core.yml`:

```bash
creds && export RESTIC_REPOSITORY="s3:https://s3.eu-west-3.amazonaws.com/$BACKUP_BUCKET/core" \
  RESTIC_PASSWORD_COMMAND="sed -n 's/^openbao_backup_restic_password: //p' $HOME/akasha-private/backup_core.yml"
t=$(umask 077; mktemp -d); creds && restic restore latest --host core --target "$t" 2>&1 | mb
ls -l "$t/var/lib/akasha-backup/openbao.snap"
tar -tzf "$t/var/lib/akasha-backup/openbao.snap" | grep -x SHA256SUMS.sealed   # a complete snapshot
export RESTIC_REPOSITORY="s3:https://s3.eu-west-3.amazonaws.com/$BACKUP_BUCKET/laptop"   # back to laptop
```

Into a fresh OpenBao (a rebuilt `core`, or a throwaway one): initialise it, unseal it with its
own new key, then `bao operator raft snapshot restore -force openbao.snap` with its root token.
It then carries the original's seal. **Restart its process**: until then it keeps its own seal
settings and refuses the original's shares (`invalid key size 33`). Unseal it with two of the
original shares. The original's tokens, PKI, AppRole and Transit keys come back with it
(ADR-0049; on 2026-12-08 with a real snapshot, ADR-0067). The audit device comes back too: the
target must be able to write `/srv/openbao/audit/audit.log` (the role makes that directory on a
rebuilt `core`), or it stays standby (HTTP 429, `failed to setup audit table` in its log).

#### Into a throwaway OpenBao on the laptop (a test, or to read one secret)

Tested on 2026-12-08 (ADR-0067, B13; that run initialised and restored with the server on
the host, and ran it in the container from the restart on, as here). The throwaway is a
**full copy of OpenBao, unsealed**:
loopback only, and deleted as soon as the test is done. In the shell of the restore above
(`$t` holds the snapshot), with the pinned `bao` and `age`:

```bash
BAO=$(readlink -f "$(mise which bao)"); P=~/akasha-private/openbao; AGE=$(mise which age)
unset BAO_TOKEN VAULT_TOKEN; export BAO_ADDR=http://127.0.0.1:8300
mkdir -p "$t/raft"; mkdir -p -m 700 "$t/srv/audit"     # audit/ made beforehand, mode 0700
cat > "$t/bao.hcl" <<EOF
ui = false
storage "raft" {
  path    = "$t/raft"
  node_id = "throwaway"
}
listener "tcp" {
  address         = "127.0.0.1:8300"
  cluster_address = "127.0.0.1:8301"
  tls_disable     = true
}
api_addr     = "http://127.0.0.1:8300"
cluster_addr = "https://127.0.0.1:8301"
EOF
# As the owner's user, in a container only so that /srv/openbao (the original's audit path)
# is a directory of $t; --network host keeps the listener on the laptop's loopback.
run() { docker run -d --name akasha-bao-restore --network host --user "$(id -u):$(id -g)" \
  -v "$t:$t" -v "$BAO:/usr/local/bin/bao:ro" -v "$t/srv:/srv/openbao" \
  debian:trixie bao server -config="$t/bao.hcl" >/dev/null; sleep 5; }
unseal() { python3 -c 'import json,sys; print(json.dumps({"key": sys.stdin.readline().strip()}))' \
  | curl -sS -X PUT --data-binary @- "$BAO_ADDR/v1/sys/unseal" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print("sealed", d.get("sealed"), "progress", d.get("progress"), d.get("errors", ""))'; }
own() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["unseal_keys_b64"][0] if sys.argv[2] == "key" else d["root_token"])' "$t/init.json" "$1"; }
run
(umask 077; bao operator init -key-shares=1 -key-threshold=1 -format=json > "$t/init.json")
own key | unseal; sleep 3
own token | { read -r k; BAO_TOKEN=$k bao operator raft snapshot restore -force "$t/var/lib/akasha-backup/openbao.snap"; }
sleep 10; docker stop akasha-bao-restore >/dev/null; docker rm akasha-bao-restore >/dev/null; run   # the restart
curl -sS "$BAO_ADDR/v1/sys/seal-status" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("t", d["t"], "n", d["n"])'   # t 2 n 3
"$AGE" -d -i $P/identity.age $P/share-1.age | unseal
"$AGE" -d -i $P/identity.age $P/share-2.age | unseal                # sealed False
sleep 5; curl -sS -o /dev/null -w 'health HTTP %{http_code}\n' "$BAO_ADDR/v1/sys/health"         # 200
```

The admin logs in there as on `core` (from 127.0.0.1, so the token's binding holds):
`"$AGE" -d -i $P/identity.age $P/admin-password.age | bao login -method=userpass -token-only
-no-store username=admin password=-`. Then delete everything:
`docker rm -f akasha-bao-restore; rm -rf "$t"; unset BAO_ADDR`.

### Rotate the access key

As `akasha-admin`, make the new key with the same one-liner, but **keep the repository's
password**: write to another file (`f=~/akasha-private/backup_core.new.yml`), then copy the line
`openbao_backup_restic_password:` from `backup_core.yml` over the new random one. A new
password would not open `core/`. Then run the role with the new file, start a run and check
it, move the new file over `backup_core.yml`, back up the laptop, and delete the old key:
`aws iam delete-access-key --user-name akasha-backup-core --access-key-id <old>`. The
AppRole's secret ID rotates with `akasha-bao-approle`, which destroys the older ones.

## mariadb: the OpenStack database's daily backup (ADR-0062)

`akasha-mariadb-backup.timer` runs `/usr/local/sbin/akasha-mariadb-backup` every day at about
02:30 (UTC) on `os-ctl01`:
1. it starts Kolla's `mariabackup` container as `kolla-ansible mariadb-backup` does: a full hot
   backup into the Docker volume `mariadb_backup` (`full-<date>/mysqlbackup-<date>.qp.xbc.xbs.gz`);
2. restic sends every full backup of the volume, append-only, with the access key of
   `akasha-backup-mariadb`: the files already sent are deduplicated, a missed day goes next time;
3. it keeps the 7 newest full backups there;
4. it pings the healthchecks.io check `akasha-mariadb-backup`, or its `/fail`. Without a ping
   for a day plus the grace, healthchecks.io posts "down" to the Discord channel.

Role `mariadb_backup` (`openstack-nodes.yml`, tag `backup`) installs it. Its private input is
`~/akasha-private/backup_mariadb.yml`: the bucket name, the access key, the repository's
password and the ping URL. The `laptop` repository backs that file up. The database user's
password stays in Kolla's `/etc/kolla/mariabackup/my.cnf` on `os-ctl01`.

At every bump of kolla-ansible, compare `ansible/roles/mariadb/tasks/backup.yml` with the
`docker run` of the script (template `akasha-mariadb-backup.j2`): it copies Kolla's.

### Once: the check on healthchecks.io

In the healthchecks.io project of ADR-0060: **Add Check**, name `akasha-mariadb-backup`, period
**1 day**, grace **6 hours**, the Discord integration on. Keep its ping URL for the next block;
never paste it in a chat or a file outside `~/akasha-private`.

### Once: the user `akasha-backup-mariadb` (as `akasha-admin`)

Session of section "Once: bucket and IAM user" (login, `mb`, `w`), then:

```bash
printf '{"Version":"2012-10-17","Statement":[{"Sid":"Bucket","Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation"],"Resource":"arn:aws:s3:::%s"},{"Sid":"Objects","Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::%s/mariadb/*"},{"Sid":"LocksOnly","Effect":"Allow","Action":"s3:DeleteObject","Resource":"arn:aws:s3:::%s/mariadb/locks/*"},{"Sid":"NeverDestroyHistory","Effect":"Deny","Action":["s3:DeleteObjectVersion","s3:PutObjectRetention","s3:PutObjectLegalHold","s3:BypassGovernanceRetention","s3:PutBucketObjectLockConfiguration","s3:PutLifecycleConfiguration","s3:PutBucketPolicy","s3:DeleteBucketPolicy","s3:PutBucketVersioning","s3:DeleteBucket"],"Resource":["arn:aws:s3:::%s","arn:aws:s3:::%s/*"]}]}' "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" "$BACKUP_BUCKET" > "$w/mariadb.json"
aws iam create-policy --policy-name akasha-backup-mariadb-repo --policy-document "file://$w/mariadb.json" --query Policy.Arn --output text 2>&1 | mb
aws iam create-user --user-name akasha-backup-mariadb --query User.Arn --output text 2>&1 | mb
aws iam attach-user-policy --user-name akasha-backup-mariadb --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-backup-mariadb-repo" 2>&1 | mb
# The whole lifecycle is replaced: read it first, and keep every rule it has.
aws s3api get-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --query 'Rules[].ID' --output text 2>&1 | mb   # locks-laptop locks-core abort-multipart
printf '%s' '{"Rules":[{"ID":"locks-laptop","Status":"Enabled","Filter":{"Prefix":"laptop/locks/"},"NoncurrentVersionExpiration":{"NoncurrentDays":7},"Expiration":{"ExpiredObjectDeleteMarker":true}},{"ID":"locks-core","Status":"Enabled","Filter":{"Prefix":"core/locks/"},"NoncurrentVersionExpiration":{"NoncurrentDays":7},"Expiration":{"ExpiredObjectDeleteMarker":true}},{"ID":"locks-mariadb","Status":"Enabled","Filter":{"Prefix":"mariadb/locks/"},"NoncurrentVersionExpiration":{"NoncurrentDays":7},"Expiration":{"ExpiredObjectDeleteMarker":true}},{"ID":"abort-multipart","Status":"Enabled","Filter":{},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]}' > "$w/lifecycle.json"
aws s3api put-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --lifecycle-configuration "file://$w/lifecycle.json" 2>&1 | mb
aws s3api get-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --query 'Rules[].ID' --output text 2>&1 | mb   # the four rules
# The access key, a random repository password and the ping URL go straight into the private
# file. The URL is read without echo; errors masked, no secret shown.
f=~/akasha-private/backup_mariadb.yml; test ! -e "$f" && (set -euo pipefail; umask 077
  read -rs -p 'Ping URL of akasha-mariadb-backup: ' hc; echo
  aws iam create-access-key --user-name akasha-backup-mariadb --query 'AccessKey.[AccessKeyId,SecretAccessKey]' \
    --output text 2> >(mb >&2) | { read -r id secret; [ -n "${secret:-}" ] || exit 1
    printf 'mariadb_backup_bucket: %s\nmariadb_backup_aws_access_key_id: %s\nmariadb_backup_aws_secret_access_key: %s\nmariadb_backup_restic_password: %s\nmariadb_backup_healthchecks_url: %s\n' \
      "$BACKUP_BUCKET" "$id" "$secret" "$(openssl rand -hex 32)" "$hc" > "$f.new"; }
  mv "$f.new" "$f") && grep -c '^mariadb_backup_' "$f"   # 5
rm -rf "$w"; aws logout --profile akasha-admin; unset AWS_PROFILE
```

Then back up the laptop (section "Back up"): the new private file is in `~/akasha-private`.

### Once: Kolla, the role, the repository

1. Kolla, once `enable_mariabackup: true` is on `main` and in the bastion's clone. MariaDB must
   not restart: its start time is the same before and after. `-t mariadb` also runs MariaDB's
   load-balancer tasks (ProxySQL, HAProxy): they restart only if their configuration drifted.

   From the laptop, before:

   ```bash
   ssh -o LogLevel=error debian@10.10.0.11 'sudo docker inspect -f "{{.State.StartedAt}}" mariadb proxysql haproxy'
   ```

   In a Kolla session on the bastion (runbook `openstack-deploy.md`), as `akasha`, with `K`
   defined in the same paste (a new shell does not have it):

   ```bash
   cd ~/akasha/infra/kolla
   K() { mise exec -- uv run --locked kolla-ansible "$@" --configdir . -i multinode </dev/null; }
   type K >/dev/null && K reconfigure -t mariadb > /run/akasha-kolla/reconfigure.log 2>&1; echo "reconfigure exit=$?"
   grep -E "^(localhost|os-c)[^ ]* +: ok=" /run/akasha-kolla/reconfigure.log                       # failed=0
   grep "^RUNNING HANDLER" /run/akasha-kolla/reconfigure.log | sed 's/ \*.*//' | sort | uniq -c    # none ("Restart MariaDB …" would be one)
   awk '/^TASK \[/{t=$0} /^changed:/{print substr(t, 1, 110)}' /run/akasha-kolla/reconfigure.log | uniq   # the mariabackup files and the backup user
   ```

   From the laptop, after: the same three start times.

2. The role, from the laptop. It ends red at its last check until a first backup exists:

   ```bash
   cd infra/ansible
   uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags backup --check -e "@$HOME/akasha-private/backup_mariadb.yml"
   uv run --locked ansible-playbook playbooks/openstack-nodes.yml --tags backup -e "@$HOME/akasha-private/backup_mariadb.yml"
   ```

3. The repository (**point of no return**: what it writes stays 90 days) and the first backup:

   ```bash
   . ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
   mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
   ssh -o BatchMode=yes debian@10.10.0.11 'sudo bash -c "set -a; . /etc/akasha/mariadb-backup/mariadb.env; set +a; akasha-mariadb-backup --init"' 2>&1 | mb
   ssh -o BatchMode=yes debian@10.10.0.11 'sudo systemctl start akasha-mariadb-backup; sudo journalctl -u akasha-mariadb-backup -n 15 --no-pager' 2>&1 | mb
   ssh -o BatchMode=yes debian@10.10.0.11 'sudo journalctl -u akasha-mariadb-backup --no-pager | grep -ci password'   # 0
   ```

   The role again: its checks pass. healthchecks.io shows the first ping. The lowest
   `MemAvailable` of `os-ctl01` during the run, from the home node's Prometheus (the last 30
   minutes, in MiB):

   ```bash
   ssh -o LogLevel=error akasha-home 'curl -s --get http://127.0.0.1:9090/api/v1/query --data-urlencode "query=min_over_time(node_memory_MemAvailable_bytes{node=\"os-ctl01\"}[30m]) / 1048576"' \
     | python3 -c 'import json, sys; print([r["value"][1] for r in json.load(sys.stdin)["data"]["result"]])'
   ```

### Check

```bash
ssh debian@10.10.0.11 'systemctl list-timers akasha-mariadb-backup.timer --no-pager; systemctl show -P Result akasha-mariadb-backup.service; sudo ls -l /var/lib/docker/volumes/mariadb_backup/_data' 2>&1 | mb
```

### Restore test (outside the live database)

From the laptop, with the session of `akasha-backup` (it may read `mariadb/`): restic streams
the newest backup to `os-cmp01`, where a throwaway container of the same MariaDB version
extracts and prepares it. Nothing is written on the laptop, on S3 or on `os-ctl01`. As run in
step 8b (2026-12-06):
* `--no-lock`: restic otherwise writes a lock file under `mariadb/locks/` even to read, and
  Object Lock keeps every version of it for 90 days. The repository is append-only and never
  pruned, so reading without a lock is safe.
* The newest backup by its epoch (`full-DD-MM-YYYY-<epoch>`, the key the backup script sorts on):
  sorting by name would pick `full-31-12-…` over `full-01-01-…`.
* The image by the tag of the live container, then the same `mariabackup --version` as on
  `os-ctl01` or a stop: quay.io does not keep old digests, so the live image's digest may no
  longer be pullable.

```bash
# In a subshell: the session's repository and password stay those of `laptop`.
( export RESTIC_REPOSITORY="s3:https://s3.eu-west-3.amazonaws.com/$BACKUP_BUCKET/mariadb" \
    RESTIC_PASSWORD_COMMAND="sed -n 's/^mariadb_backup_restic_password: //p' $HOME/akasha-private/backup_mariadb.yml"
  set -euo pipefail
  creds
  p=$(restic --no-lock ls latest --host os-ctl01 2> >(mb >&2) | grep '[.]xbs[.]gz$' | sort -t- -k5,5n | tail -1)
  echo "file: ${p#/var/lib/docker/volumes/mariadb_backup/_data/}"
  img=$(ssh -o LogLevel=error debian@10.10.0.11 'sudo docker inspect -f "{{.Config.Image}}" mariadb')
  echo "tag: $img"
  live=$(ssh -o LogLevel=error debian@10.10.0.11 'sudo docker exec mariadb mariabackup --version 2>&1')
  # The image goes away from os-cmp01 even when a step fails.
  trap 'ssh -o LogLevel=error debian@10.10.0.21 "sudo docker rmi $img" >/dev/null' EXIT
  ssh -o LogLevel=error debian@10.10.0.21 "sudo docker pull -q $img"
  new=$(ssh -o LogLevel=error debian@10.10.0.21 "sudo docker run --rm --network none --entrypoint mariabackup $img --version 2>&1")
  echo "os-ctl01: $live"; echo "pulled:   $new"
  [ "$live" = "$new" ] || { echo "versions differ: stop"; exit 3; }
  creds && restic --no-lock dump latest --host os-ctl01 "$p" 2> >(mb >&2) | ssh -o LogLevel=error debian@10.10.0.21 \
    "sudo docker run --rm -i --network none --entrypoint bash $img -c 'set -eo pipefail; mkdir /tmp/r; gunzip | mbstream -x -C /tmp/r; mariabackup --prepare --use-memory=256M --target-dir /tmp/r > /tmp/prepare.log 2>&1; tail -1 /tmp/prepare.log; du -sh /tmp/r'" ); echo "restore test exit=$?"
# the file, the tag, two identical version lines, "… completed OK!", the size of the prepared
# directory, exit=0. "versions differ" (exit=3): the tag moved to a new MariaDB; restore with an
# image of the live version instead.
```

Step 8b's result: the same version on both sides, `completed OK!`, 108M prepared.

A real restore follows Kolla's `doc/source/admin/mariadb-backup-and-restore.rst` ("Full"): the
prepared directory replaces the content of the volume `mariadb` while MariaDB is stopped.

### Rotate the access key

As for `core` (above), with `backup_mariadb.yml`: keep `mariadb_backup_restic_password` and
`mariadb_backup_healthchecks_url` from the old file.

## k3s: the cluster's etcd, twice a day (ADR-0077)

K3s takes a snapshot of etcd every day at 00:00 and 12:00 (UTC) in
`/var/lib/rancher/k3s/server/db/snapshots` and keeps the 5 newest. `akasha-k3s-backup.timer` runs
`/usr/local/sbin/akasha-k3s-backup` half an hour later on `k3s-server-1`:
1. the newest snapshot must be less than 13 hours old;
2. restic sends the directory, append-only, with the access key of `akasha-backup-k3s`;
3. it pings the healthchecks.io check `akasha-k3s-backup`, or its `/fail`.

Role `k3s_backup` (`k3s.yml`, only with `--tags backup`) installs it. Its private input is
`~/akasha-private/backup_k3s.yml`, backed up by `laptop`. **A snapshot cannot be restored without the
server's token**, nor started again without the agents' token: both in OpenBao (`kv/k3s/server-token`,
`kv/k3s/agent-token`, runbook [k3s.md](k3s.md)).

### Once: the check on healthchecks.io

**Add Check**, name `akasha-k3s-backup`, period **12 hours**, grace **3 hours**, the Discord integration
on. Keep its ping URL for the next block; never paste it elsewhere.

### Once: the user `akasha-backup-k3s` (as `akasha-admin`)

```bash
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # browser: akasha-admin + MFA
export AWS_PROFILE=akasha-admin AWS_REGION=eu-west-3; . ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
aws sts get-caller-identity --query Arn --output text 2>&1 | mb      # …:user/akasha-admin
w=$(umask 077; mktemp -d)
python3 - "$BACKUP_BUCKET" > "$w/k3s.json" <<'PY'
import json, sys
b = "arn:aws:s3:::" + sys.argv[1]
print(json.dumps({"Version": "2012-10-17", "Statement": [
    {"Sid": "Bucket", "Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": b},
    {"Sid": "Objects", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": b + "/k3s/*"},
    {"Sid": "LocksOnly", "Effect": "Allow", "Action": "s3:DeleteObject", "Resource": b + "/k3s/locks/*"},
    {"Sid": "NeverDestroyHistory", "Effect": "Deny", "Action": [
        "s3:DeleteObjectVersion", "s3:PutObjectRetention", "s3:PutObjectLegalHold",
        "s3:BypassGovernanceRetention", "s3:PutBucketObjectLockConfiguration",
        "s3:PutLifecycleConfiguration", "s3:PutBucketPolicy", "s3:DeleteBucketPolicy",
        "s3:PutBucketVersioning", "s3:DeleteBucket"], "Resource": [b, b + "/*"]}]}))
PY
aws iam create-policy --policy-name akasha-backup-k3s-repo --policy-document "file://$w/k3s.json" --query Policy.Arn --output text 2>&1 | mb
aws iam create-user --user-name akasha-backup-k3s --query User.Arn --output text 2>&1 | mb
aws iam attach-user-policy --user-name akasha-backup-k3s --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-backup-k3s-repo" 2>&1 | mb
```

The lifecycle is replaced as a whole: the block reads it, adds one rule to those it has, and shows both
lists. Stop if the first list is empty.

```bash
aws s3api get-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --output json > "$w/old.json"
python3 - "$w/old.json" > "$w/new.json" <<'PY'
import json, sys
rules = json.load(open(sys.argv[1]))["Rules"]
assert {"locks-laptop", "locks-core", "locks-mariadb", "abort-multipart"} <= {r["ID"] for r in rules}
rules = [r for r in rules if r["ID"] != "locks-k3s"] + [{
    "ID": "locks-k3s", "Status": "Enabled", "Filter": {"Prefix": "k3s/locks/"},
    "NoncurrentVersionExpiration": {"NoncurrentDays": 7}, "Expiration": {"ExpiredObjectDeleteMarker": True}}]
print(json.dumps({"Rules": rules}))
PY
[ -s "$w/new.json" ] && aws s3api put-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --lifecycle-configuration "file://$w/new.json" 2>&1 | mb
python3 -c 'import json,sys; print("before:", *[r["ID"] for r in json.load(open(sys.argv[1]))["Rules"]])' "$w/old.json"
echo "after:  $(aws s3api get-bucket-lifecycle-configuration --bucket "$BACKUP_BUCKET" --query 'Rules[].ID' --output text 2>&1 | mb)"   # the same and locks-k3s
```

The access key, a random password and the ping URL go straight into the private file:

```bash
f=~/akasha-private/backup_k3s.yml; test ! -e "$f" && (set -euo pipefail; umask 077
  read -rs -p 'Ping URL of akasha-k3s-backup: ' hc; echo
  [[ $hc =~ ^https://hc-ping\.com/[0-9a-f-]{36}$ ]] || { echo "not a ping URL, nothing created" >&2; exit 1; }
  aws iam create-access-key --user-name akasha-backup-k3s --query 'AccessKey.[AccessKeyId,SecretAccessKey]' \
    --output text 2> >(mb >&2) | { read -r id secret; [ -n "${secret:-}" ] || exit 1
    printf 'k3s_backup_bucket: %s\nk3s_backup_aws_access_key_id: %s\nk3s_backup_aws_secret_access_key: %s\nk3s_backup_restic_password: %s\nk3s_backup_healthchecks_url: %s\n' \
      "$BACKUP_BUCKET" "$id" "$secret" "$(openssl rand -hex 32)" "$hc" > "$f.new"; }
  mv "$f.new" "$f") && grep -c '^k3s_backup_' "$f"   # 5
rm -rf "${w:?}"; aws logout --profile akasha-admin; unset AWS_PROFILE
```

Then back up the laptop (section "Back up").

### Once: the role, the repository

The role ends red at its last check until a first backup exists:

```bash
cd infra/ansible
uv run --locked ansible-playbook playbooks/k3s.yml -T 30 --tags backup -e "@$HOME/akasha-private/lab_vms.yml" -e "@$HOME/akasha-private/backup_k3s.yml"
```

The repository (**point of no return**: what it writes stays 90 days) and the first backup; then the role
again, whose checks pass:

```bash
. ~/akasha-private/aws-l0-state.env; . ~/akasha-private/aws-backup.env
mb() { sed "s/$ACCOUNT/<account>/g; s/$BACKUP_BUCKET/<backup-bucket>/g; s/$BUCKET/<bucket>/g"; }
S=debian@10.20.0.162
ssh -o LogLevel=error $S 'sudo bash -c "set -a; . /etc/akasha/k3s-backup/k3s.env; set +a; akasha-k3s-backup --init"' 2>&1 | mb
ssh -o LogLevel=error $S 'sudo systemctl start akasha-k3s-backup; sudo journalctl -u akasha-k3s-backup -n 20 --no-pager -o cat; systemctl show akasha-k3s-backup -p Result -p MemoryPeak' 2>&1 | mb
```

### Check

The newest snapshot out of the repository is the one on the server, byte for byte:

```bash
ssh -o LogLevel=error $S 'sudo bash -s' <<'EOF' 2>&1 | mb
set -a; . /etc/akasha/k3s-backup/k3s.env; set +a
d=/var/lib/rancher/k3s/server/db/snapshots; n=$(ls -t $d | head -1); echo "$n"
sha256sum < "$d/$n"; restic --no-lock dump latest --host k3s-server-1 "$d/$n" | sha256sum
EOF
```

### Before a risky change

A fresh snapshot, sent at once. Those taken by hand are never removed by K3s: delete them later with
`sudo k3s etcd-snapshot delete <name>`.

```bash
ssh -o LogLevel=error $S 'sudo k3s etcd-snapshot save && sudo systemctl start akasha-k3s-backup && systemctl show akasha-k3s-backup -p Result'
```

### Rotate the access key

As for `core` (above), with `backup_k3s.yml`: keep `k3s_backup_restic_password` and
`k3s_backup_healthchecks_url` from the old file.

## Failure modes

* **`ExpiredToken` or `AccessDenied` from restic**: run `creds` again; if the 12-hour session
  is over, `aws login` first. restic reads only the environment's credentials.
* **An unexpected upload** (a wrong path, an attacker): it stays 90 days and is billed. The
  account's 1 USD budget alert (runbook `aws-l0-state.md`) is the warning; IAM cannot cap
  the size.
* **Repository password lost** (keyring and paper): the backups cannot be read. Make a new
  repository and back up again.
* **A version must be deleted** before 90 days: impossible in compliance mode, even for root.
  restic encrypts everything, so nothing in the bucket is readable without the password.
