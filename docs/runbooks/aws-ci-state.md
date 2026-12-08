# AWS bucket for the L2 and L3 OpenTofu states

Design: [ADR-0032](../adr/0032-ci-states-in-aws-s3.md) and
[ADR-0067](../adr/0067-l2-state-bucket-encryption-and-credentials.md). Creates, once, in the
owner's AWS account:

* a second versioned S3 bucket in `eu-west-3`, only for the states of L2 and L3, set like the
  L0 bucket ([aws-l0-state.md](aws-l0-state.md));
* the policy `akasha-ci-state`, attached to the existing user `akasha-l0`: read and write the
  two states and their locks, nothing else.

CI's own access (GitHub OIDC roles) comes later (P3 step 3d). Run the shell steps in **bash**,
on the laptop, with the pinned AWS CLI (`mise exec -- aws …` or a mise-activated shell).
Nothing here touches `insa` or the lab.

The bucket name and the account ID never go into the repository, a commit or a pasted output:
they live in `~/akasha-private/aws-ci-state.env`, and every output meant to be pasted goes
through `m` (step 1), which masks them.

## 1. As `akasha-admin`: sign in and set the private variables

```bash
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # browser: akasha-admin + MFA
export AWS_PROFILE=akasha-admin AWS_REGION=eu-west-3

f=~/akasha-private/aws-ci-state.env
if [ -s "$f" ]; then . "$f"; else
  ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
  if [ -n "$ACCOUNT" ]; then
    BUCKET=akasha-tfstate-ci-$(openssl rand -hex 4)          # globally unique name
    (umask 077; printf 'BUCKET=%s\nACCOUNT=%s\nKEY_L2=%s\nKEY_L3=%s\n' \
      "$BUCKET" "$ACCOUNT" "l2/terraform.tfstate" "l3/terraform.tfstate" > "$f")
    . "$f"
  else
    echo "STOP: not signed in as akasha-admin"
  fi
fi
m() { sed "s/$ACCOUNT/<account>/g; s/$BUCKET/<bucket>/g"; }   # mask before pasting
w=$(umask 077; mktemp -d)

aws sts get-caller-identity --query Arn --output text | m    # …:user/akasha-admin
ls -l "$f" | cut -d' ' -f1                                    # -rw-------
```

## 2. Bucket

The same settings as the L0 bucket.

```bash
aws s3api create-bucket --bucket "$BUCKET" \
  --create-bucket-configuration LocationConstraint=eu-west-3 | m
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-ownership-controls --bucket "$BUCKET" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

cat > "$w/tls-only.json" <<EOF
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny",
 "Principal":"*","Action":"s3:*",
 "Resource":["arn:aws:s3:::$BUCKET","arn:aws:s3:::$BUCKET/*"],
 "Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
EOF
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "file://$w/tls-only.json"

# An old version is removed only when it is older than 180 days AND not among the 100 newest.
cat > "$w/lifecycle.json" <<'EOF'
{"Rules":[{"ID":"state-history","Status":"Enabled","Filter":{},
 "NoncurrentVersionExpiration":{"NoncurrentDays":180,"NewerNoncurrentVersions":100},
 "Expiration":{"ExpiredObjectDeleteMarker":true},
 "AbortIncompleteMultipartUpload":{"DaysAfterInitiation":7}}]}
EOF
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" \
  --lifecycle-configuration "file://$w/lifecycle.json"
```

## 3. Policy `akasha-ci-state` on `akasha-l0`

`s3:ListBucket` has no prefix condition: the first `init` reads a missing key (ADR-0031). No
`DeleteObjectVersion`: the user cannot erase history.

```bash
cat > "$w/ci-state.json" <<EOF
{"Version":"2012-10-17","Statement":[
 {"Sid":"ListBucket","Effect":"Allow","Action":"s3:ListBucket",
  "Resource":"arn:aws:s3:::$BUCKET"},
 {"Sid":"States","Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],
  "Resource":["arn:aws:s3:::$BUCKET/$KEY_L2","arn:aws:s3:::$BUCKET/$KEY_L3"]},
 {"Sid":"Locks","Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject"],
  "Resource":["arn:aws:s3:::$BUCKET/$KEY_L2.tflock","arn:aws:s3:::$BUCKET/$KEY_L3.tflock"]}]}
EOF
aws iam create-policy --policy-name akasha-ci-state \
  --policy-document "file://$w/ci-state.json" --query Policy.Arn --output text | m
aws iam attach-user-policy --user-name akasha-l0 \
  --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-ci-state"
```

## 4. Read back, then sign the administrator out

```bash
aws s3api get-bucket-versioning --bucket "$BUCKET"                       # Enabled
aws s3api get-public-access-block --bucket "$BUCKET"                     # four true
for c in ownership-controls encryption policy lifecycle-configuration; do
  aws s3api "get-bucket-$c" --bucket "$BUCKET" | m; done
aws iam list-attached-user-policies --user-name akasha-l0 \
  --query 'AttachedPolicies[].PolicyName' --output text                  # three policies
rm -rf "$w"
aws logout --profile akasha-admin; unset AWS_PROFILE
ls ~/.aws/login/cache 2>/dev/null                            # no akasha-admin session left
```

`akasha-l0` must list `akasha-l0-state`, `SignInLocalDevelopmentAccess` and
`akasha-ci-state`.

## 5. Check as `akasha-l0` — only before the first L2 apply

These tests write the lock object without OpenTofu's conditional write: **never run them once
an L2 state exists**, they could overwrite a real lock. IAM changes take a few seconds to
spread: if a check fails right after step 3, wait and retry.

```bash
aws login --profile akasha-l0 --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # if the session has expired
export AWS_PROFILE=akasha-l0 AWS_REGION=eu-west-3; . ~/akasha-private/aws-ci-state.env
m() { sed "s/$ACCOUNT/<account>/g; s/$BUCKET/<bucket>/g"; }
aws sts get-caller-identity --query Arn --output text | m    # …:user/akasha-l0
t=$(mktemp); echo test > "$t"; L="$KEY_L2.tflock"
v=$(aws s3api put-object --bucket "$BUCKET" --key "$L" --body "$t" --query VersionId --output text)
aws s3api delete-object --bucket "$BUCKET" --key "$L" --version-id "$v" 2>&1 \
  | grep -qE 'AccessDenied|403' && echo "ok: deleting a version is denied"
aws s3api delete-object --bucket "$BUCKET" --key "$L" >/dev/null && echo "ok: lock can be released"
for k in "$KEY_L2" "$KEY_L3"; do
  aws s3api head-object --bucket "$BUCKET" --key "$k" 2>&1 \
    | grep -qE '404|Not Found' && echo "ok: empty ${k%%/*} state reads as not found"
done
aws s3 cp "$t" "s3://$BUCKET/other" 2>&1 | grep -qE 'AccessDenied|403' && echo "ok: other keys denied"
rm -f "$t"
```

Each line must print its `ok:` message (five in all); a missing line is a failed check. A 403
instead of 404 on `head-object` means `s3:ListBucket` is missing and `tofu init` would fail.

## 6. Partial backend configuration of L2

Private (`~/akasha-private/l2.s3.tfbackend`, mode 600); credentials are not put in it,
OpenTofu reads them from `AWS_PROFILE=akasha-l0`:

```bash
. ~/akasha-private/aws-ci-state.env
(umask 077; printf 'bucket       = "%s"\nkey          = "%s"\nregion       = "eu-west-3"\nuse_lockfile = true\n' \
  "$BUCKET" "$KEY_L2" > ~/akasha-private/l2.s3.tfbackend)
sed "s/$BUCKET/<bucket>/" ~/akasha-private/l2.s3.tfbackend; ls -l ~/akasha-private/l2.s3.tfbackend | cut -d' ' -f1
```

Then back up `~/akasha-private` with restic (runbook [backups.md](backups.md)), so that the
new files are off the laptop.

## Roll back

This destroys the L2 and L3 states and their history. Only after the owner confirms, and after
checking that an off-AWS copy of the latest encrypted states exists (when any exists). As
`akasha-admin`, in bash:

```bash
aws login --profile akasha-admin --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'; export AWS_PROFILE=akasha-admin
. ~/akasha-private/aws-ci-state.env; w=$(umask 077; mktemp -d)
for k in Versions DeleteMarkers; do                           # up to 1000 per call: repeat
  aws s3api list-object-versions --bucket "$BUCKET" --output json \
    --query "{Objects:($k||\`[]\`)[].{Key:Key,VersionId:VersionId}}" > "$w/d.json"
  grep -q VersionId "$w/d.json" && aws s3api delete-objects --bucket "$BUCKET" --delete "file://$w/d.json"
done
aws s3api delete-bucket --bucket "$BUCKET"
aws iam detach-user-policy --user-name akasha-l0 --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-ci-state"
aws iam delete-policy --policy-arn "arn:aws:iam::$ACCOUNT:policy/akasha-ci-state"
rm -rf "$w"; aws logout --profile akasha-admin
```

`akasha-l0` keeps its L0 and `openbao` policies.
