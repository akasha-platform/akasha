---
status: accepted
date: 2026-12-08
decision-makers: dhuy21
---

# The L2 and L3 states: bucket, Transit encryption, and the credentials of the hand-applied L2

## Context and Problem Statement

ADR-0032 put the states of the CI-applied layers (L2, L3) in a second AWS S3 bucket, encrypted
with OpenTofu's `openbao` key provider and OpenBao Transit, and left open: the offline backup of
the Transit keys (open question B13), an off-AWS copy of the states (B14), and the key provider
against OpenBao 2.7 (A7). On 2026-12-07 the owner chose to apply L2 by hand from the laptop
before CI exists (ADR-0032 Updates); its content is ADR-0066. P3 step 3b settles how the laptop
reaches the bucket, the Transit key and the OpenStack APIs.

Facts found on 2026-12-08:
* The key provider asks Transit for a new data key on every write
  (`<transit_engine_path>/datakey/plaintext/<key_name>`), encrypts with it and stores only the
  key's ciphertext in the state's metadata; reading calls `<path>/decrypt/<key_name>`. It reads
  `BAO_TOKEN` and `BAO_ADDR`; its default address is `https://127.0.0.1:8200`. Its docs claim
  compatibility with Vault 1.14 and name no OpenBao version; it uses OpenBao's own client
  (`github.com/openbao/openbao/api/v2`). The docs advise one key per state. VERIFIED:
  https://opentofu.org/docs/language/state/encryption/,
  `internal/encryption/keyprovider/openbao/{config,provider,client}.go`.
* Transit's `exportable` and `allow_plaintext_backup` "cannot be disabled" once set;
  `transit/backup/<key>` returns every version of the key in clear. VERIFIED:
  https://openbao.org/docs/api/secret/transit/.
* `core` takes a Raft snapshot of OpenBao every day and copies it off-site; a full restore
  into a fresh OpenBao was tested in a container (ADR-0049). The Transit docs do not say that
  a snapshot holds the keys; it holds all of OpenBao's storage, where the keys live (INFERRED).
* The laptop holds no OpenStack credential: the admin's `clouds.yaml` exists only in the
  bastion's tmpfs (ADR-0054), built from the Kolla passwords in OpenBao (ADR-0052).
* Keystone's catalog gives the public endpoints as `https://api.akasha.internal:<port>`
  (ADR-0053). The router's Unbound serves that name to `10.10.0.0/24` and `10.20.0.0/24` only
  (ADR-0028), and the laptop, on the tailnet, does not resolve it.

## Decision Drivers

* Neither the bucket nor OpenBao alone reveals a state (ADR-0032).
* No software holds the cloud's `admin` password (ADR-0066); every credential revocable alone.
* No one-way setting without need; nothing new on `insa`, the lab's network or the tailnet
  without need (ADR-0027).
* The same bucket, keys and policies serve CI later (P3 step 3d).

## Considered Options

The owner chose among these on 2026-12-08:
* **Backup of the Transit keys (B13)**: the daily Raft snapshots with a restore test · exportable
  keys with a plaintext backup kept encrypted with age.
* **Off-AWS copy of the states (B14)**: after every apply, as for L0 · none.
* **The laptop's OpenStack credential**: a dedicated user `tofu-l2` · the Kolla `admin`
  password read from OpenBao for each session.
* **Who creates `tofu-l2`**: the bastion, the operator allowed to create one KV secret · the
  laptop, with the Kolla `admin` password. Changed by the owner the same day (Updates): the
  bastion creates it and the laptop writes the secret.
* **The laptop's AWS identity for the bucket**: a new policy on `akasha-l0` · a new IAM user.
* **The token for Transit**: a child token with a narrow policy · the admin's token.
* **Resolving `api.akasha.internal` on the laptop**: one `/etc/hosts` line · Tailscale split DNS
  to the router's Unbound · `endpoint_overrides` with addresses in the provider.

## Decision Outcome

Chosen by the owner on 2026-12-08 (the first option of each topic above). Done in three steps:

* **3b-1, AWS** (runbook [aws-ci-state.md](../runbooks/aws-ci-state.md)):
  * a second bucket `akasha-tfstate-ci-<random>` in `eu-west-3`, set like the L0 bucket
    (versioning, Block Public Access, `BucketOwnerEnforced`, SSE-S3, TLS-only policy, the same
    lifecycle rule); keys `l2/terraform.tfstate` and `l3/terraform.tfstate`, no workspaces;
  * the policy `akasha-ci-state`, attached to `akasha-l0`: `s3:ListBucket` on the bucket, read
    and write on the two state keys, read, write and delete on their `.tflock`; no
    `DeleteObjectVersion`. The bucket name stays in `~/akasha-private/`. CI's roles (GitHub
    OIDC, ADR-0032) are added in step 3d.
* **3b-2, OpenBao** (stack `openbao`):
  * a Transit mount and two keys, `tofu-l2` and `tofu-l3` (`aes256-gcm96`, neither exportable
    nor with a plaintext backup, never deletable, `prevent_destroy`);
  * the policy `tofu-l2-state`: `update` on `transit/datakey/plaintext/tofu-l2` and
    `transit/decrypt/tofu-l2` only. For each session the laptop creates, with the admin's
    token, a child token of one hour with that policy alone, and gives it to OpenTofu as
    `BAO_TOKEN`; the key provider's `address` is set to the SSH tunnel's
    `http://127.0.0.1:8200`;
  * **B13**: the keys are backed up by the daily Raft snapshots only. Acceptance test: once a
    snapshot taken after the keys' creation is off-site, it is restored into a throwaway
    OpenBao and decrypts a test state;
  * **A7**: the key provider is tested against OpenBao 2.7 with a throwaway local state before
    the first use of the bucket.
* **3b-3, OpenStack and the laptop**:
  * the user `tofu-l2` in the `Default` domain, role `admin` on the `admin` project, with one
    application credential without expiry, created on the bastion from the admin's
    `clouds.yaml` (script `infra/scripts/tofu_l2_credential.py`). Its password is random,
    used once to create the credential and never stored; a lost credential is replaced by
    deleting the user and running the script again;
  * the script prints the credential as one line of JSON, which the laptop writes to
    `kv/openstack/tofu-l2` with the admin's token through the tunnel (`-cas=0`); the laptop
    reads it the same way, for the session only. No policy changes;
  * one line in the laptop's `/etc/hosts`, `10.10.0.101 api.akasha.internal`, marked as
    akasha's; the CA is `infra/pki/akasha-root-ca.crt`.
* **B14**: after every apply of L2 (and L3 while applied by hand), the raw encrypted object is
  copied off AWS as for L0: `~/akasha-private/backups/` and the restic repository `laptop`.

### Consequences

* Good, because neither the bucket nor OpenBao alone reveals a state, and the token OpenTofu
  holds can only wrap and unwrap the L2 key, for an hour.
* Good, because the Kolla `admin` password never leaves the bastion, and `tofu-l2` can be
  revoked alone.
* Good, because no one-way setting is turned on, and nothing changes on `insa`, the lab's
  network or the tailnet.
* Bad, because a lost Transit key comes back only with a whole snapshot, which rolls back all
  of OpenBao: in practice it is restored into a throwaway OpenBao, the state is decrypted
  there and written again with the live key.
* Bad, because `tofu-l2` holds the `admin` role: in Keystone, admin on one project is admin of
  the whole cloud. A separate user brings revocation and audit, not less privilege.
* Bad, because `akasha-l0` now reaches two buckets: a stolen laptop session reaches both
  (still encrypted).
* Bad, because the `/etc/hosts` line is a manual step on each laptop.

### Confirmation

* 3b-1: the bucket's settings and `akasha-l0`'s policies read back; as `akasha-l0`, before any
  state: deleting a version is denied, the lock can be written and released, the empty state
  key reads as not found, any other key is denied.
* 3b-2: A7 (a throwaway state written and read back through `tofu-l2`; the stored object holds
  only the wrapped key and the ciphertext; without the token, a plan fails); the child token
  cannot use `tofu-l3` or read KV; the B13 restore test.
* 3b-3: the laptop authenticates to Keystone with the credential over TLS verified by the
  lab's root CA, as `tofu-l2` on the project `admin`; a second run of the script is refused.

## More Information

* OpenTofu state encryption: https://opentofu.org/docs/language/state/encryption/
* OpenBao Transit API: https://openbao.org/docs/api/secret/transit/
* Keystone application credentials:
  https://docs.openstack.org/keystone/latest/user/application_credentials.html
* Related: ADR-0028, ADR-0031, ADR-0032, ADR-0049, ADR-0052, ADR-0053, ADR-0054, ADR-0066;
  open questions A7, B13, B14.

## Updates

* 2026-12-08 (step 3b-1 done, runbook [aws-ci-state.md](../runbooks/aws-ci-state.md)): as
  `akasha-admin`, the bucket was created and read back (versioning enabled, the four Block
  Public Access settings true, `BucketOwnerEnforced`, SSE-S3 with SSE-C blocked by AWS, the
  TLS-only policy, the lifecycle rule); `akasha-l0` holds `akasha-l0-state`,
  `SignInLocalDevelopmentAccess` and `akasha-ci-state`; the administrator was signed out and
  no session stayed cached. As `akasha-l0`, before any state: deleting a version is denied, the
  lock can be written and released, the empty `l2` and `l3` states read as not found, any other
  key is denied. `~/akasha-private/l2.s3.tfbackend` (0600) exists and the laptop's restic
  repository holds it. `aws login` prints the account ID: every runbook now passes it through
  `sed`.
* 2026-12-08 (step 3b-2a done, answers open question A7; runbook
  [opentofu-l2.md](../runbooks/opentofu-l2.md)):
  * The stack `openbao` added the mount `transit`, the keys `tofu-l2` and `tofu-l3` and the
    policy `tofu-l2-state` (4 added; the next plan was empty). Read back: both keys
    `aes256-gcm96`, not exportable, no plaintext backup, not deletable, version 1. The Vault
    provider 5.13.0 creates and reads Transit keys on OpenBao 2.7.3 without error. The
    encrypted state of `openbao` was copied off AWS.
  * OpenTofu 1.13.9's `openbao` key provider works against OpenBao 2.7.3, with a throwaway
    local state and a child token holding `tofu-l2-state` only: apply, then a plan with no
    change (the state decrypts); the stored state holds only `encrypted_data`,
    `encryption_version`, `lineage`, `meta` (alias `tofu-l2`) and `serial`, without the
    resource's clear text; without a token the plan stops (`Unable to fetch encryption key
    data`). The child token is refused `tofu-l3`, the KV mount and the key's rotation.
  * **The key provider falls back to `VAULT_TOKEN`** when `BAO_TOKEN` is missing (a plan with
    the admin's token in `VAULT_TOKEN` only succeeded). The L2 session therefore unsets
    `VAULT_TOKEN` and keeps the admin's token in an unexported variable; the L2 stack never
    runs in the session of the stack `openbao`, which exports it. CI's wrapper (step 3d) must
    clear both variables as well.
  * The test's encrypted state is kept on the laptop for the restore test (step 3b-2b).
* 2026-12-08 (step 3b-3, owner's choices): the bastion still creates `tofu-l2` and its
  credential, but **the laptop writes the secret** to OpenBao, piped from the bastion's script
  into `bao kv put` with the admin's token, instead of the operator writing it: the operator
  would have needed a new way to log in on the bastion and a wider policy, and the Kolla
  `admin` password stays on the bastion either way. The credential has **no expiry**, reviewed
  at step 3d. An independent review of the script found that a second `openstack.connect()`
  under `OS_CLOUD` keeps the admin's auth from `clouds.yaml`: the login as `tofu-l2` now reads
  neither `clouds.yaml` nor the environment and checks the user it got.
* 2026-12-08 (step 3b-3 done, runbook [opentofu-l2.md](../runbooks/opentofu-l2.md)): the
  laptop's `/etc/hosts` line resolves `api.akasha.internal`, and Keystone's public endpoint
  answers over TLS verified by the lab's root CA. In a Kolla session, after OpenBao's checks
  (the admin may create the secret, which did not exist), the script created `tofu-l2`,
  checked its role and created its credential; the laptop wrote it to `kv/openstack/tofu-l2`
  (version 1, fields `id` and `secret`), never displayed. A login with the credential got HTTP
  201 as `tofu-l2` on the project `admin`, with the roles `admin`, `manager`, `member` and
  `reader`; a second run of the script was refused. The Kolla session was cleaned, the admin's
  token revoked.
* 2026-12-08 (step 3b-2b done, **B13 confirmed**; runbook [backups.md](../runbooks/backups.md),
  "Restore OpenBao"): a run of `akasha-openbao-backup` by hand after the keys' creation sent
  snapshot `e0854e17` through the usual path (AppRole, restic, S3). On the laptop it was
  restored into a throwaway OpenBao 2.7.3 (loopback only), unsealed with two of the original
  shares; the key `tofu-l2` came back (`aes256-gcm96`, version 1), and a child token with
  `tofu-l2-state` decrypted the A7 test state (a plan with no change). The throwaway, its
  files and the test state were then deleted. Found on the way, now in the runbook:
  * after `raft snapshot restore -force`, the throwaway sealed itself but kept its own seal
    settings (1 share) until its process was restarted; after a restart it asked for the
    original's 2 of 3 shares;
  * the audit device is stored with the data: once unsealed, the restored OpenBao refuses to
    become active (HTTP 429, "failed to setup audit table") until it can write
    `/srv/openbao/audit/audit.log`, and it creates a missing directory with the file's mode
    0600, which it then cannot enter. On the laptop the throwaway therefore ran in a container
    as the owner's user, with a directory of the temporary tree, `audit/` made beforehand with
    mode 0700, mounted at `/srv/openbao`.
* 2026-12-08 ([ADR-0068](0068-ci-pull-based-tofu-agent.md)): CI's plans of pull requests run
  without any OpenStack credential (`-refresh=false`); experiment 3d-1 showed that a `reader`
  user can neither read L2's identity objects nor plan it correctly, so no read-only
  `tofu-l2` exists. The runner VM's agent uses `tofu-l2`'s credential for the plans and
  applies of `main` only.
