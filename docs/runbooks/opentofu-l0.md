# OpenTofu L0 stack (`infra/opentofu/live/l0-host`)

Design: [ADR-0007](../adr/0007-opentofu-and-providers.md),
[ADR-0031](../adr/0031-l0-state-in-aws-s3.md), [ADR-0032](../adr/0032-ci-states-in-aws-s3.md).
Only the owner runs this stack, from the laptop, in an unlocked desktop session. The state is
in the L0 bucket (created with [aws-l0-state.md](aws-l0-state.md)), encrypted client-side
with a passphrase kept in the desktop keyring (GNOME Keyring) and on paper.

## Once: create the passphrase

In your own terminal, not inside an agent or a recorded session:

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)"
uv run --locked python infra/opentofu/scripts/tofu_passphrase.py --init l0
# write the 8 groups on paper, then:
clear; printf '\e[3J'
uv run --locked python infra/opentofu/scripts/tofu_passphrase.py --verify l0   # type it back from paper
```

`--init` generates a 64-character passphrase from letters and digits that are easy to read back
(no 0/O, 1/l/I), stores it in GNOME Keyring (service `akasha-opentofu`, user `l0`) and shows it
once. It refuses to replace an existing passphrase. `--check l0` tells whether it exists;
`--restore l0` stores a paper copy again if the keyring lost it. The script only uses the
desktop's Secret Service and gives up after 45 s (for example when the keyring is locked and
its unlock prompt is not answered). Keep `TF_ENCRYPTION` unset: it would be merged into the
stack's encryption configuration.

Without this passphrase the state cannot be read: losing both the laptop's keyring and the
paper means rebuilding the state by import (ADR-0031).

## Every session

```bash
cd ~/Documents/dev/Projets/akasha && eval "$(mise activate bash)"
aws login --profile akasha-l0 --region eu-west-3 2>&1 | sed -E 's/[0-9]{12}/<account>/g'  # when the session has expired
export AWS_PROFILE=akasha-l0 AWS_REGION=eu-west-3
export TF_VAR_ssh_public_key="$(cat ~/.ssh/id_ed25519.pub)"   # key allowed on the lab VMs
cd infra/opentofu/live/l0-host
tofu init -input=false -backend-config="$HOME/akasha-private/l0.s3.tfbackend"   # once per checkout
tofu plan -out=l0.plan
tofu apply l0.plan
```

The plan file is encrypted too (`enforced`), and `*.plan` is git-ignored. OpenTofu calls the
passphrase script through `mise exec`, so the pinned uv and the locked environment are used.

## Base images

Before an apply that creates a VM, fetch and check the pinned images (ADR-0033):

```bash
uv run --locked python infra/opentofu/scripts/fetch_image.py debian13
```

The image is kept in `~/.cache/akasha/images/` only if its size and SHA-512 match
`infra/opentofu/live/l0-host/images.json`; OpenTofu refuses a cached file that does not match.

## VMs (step 6b on)

After every apply, a second `tofu plan` must show **no change**: any domain change restarts
the VM. Look at a VM from `insa` (the owner is in the `libvirt` group):

```bash
virsh -c qemu:///system list --all
virsh -c qemu:///system dumpxml router | less
virsh -c qemu:///system console router          # leave with Ctrl+]
sudo tail -n 50 /var/log/libvirt/qemu/router-serial.log   # the whole console output (every boot)
```

**A VM resets in a loop right after GRUB's `Booting 'Debian GNU/Linux'`**, with no
`Loading Linux` line in its serial log: it has no video device (ADR-0034). Check
`virsh -c qemu:///system dumpxml <vm> | grep -A2 '<video'`.

**After a host reboot** the VMs stay off (ADR-0033): check that `lv_images` is mounted
(`findmnt /var/lib/libvirt/akasha`; without it the pool `akasha` cannot start, by design), run
the checks of `host-firewall.md` ("Check after every reboot"), then
`virsh -c qemu:///system start router`, then the other VMs.

**Destroying the whole stack** on purpose: the base images carry `prevent_destroy`; remove that
line in `images.tf` first.

**Rebuilding one VM** (done for the router in step 6b-4). The OpenStack nodes are one
`for_each` module: target one of them as `-target='module.os_node["os-cmp01"]'` (quotes
included). Destroying `os-ctl01` detaches `lv_cinder` without deleting it (ADR-0041). After P2,
Cinder's volume group stays on it while Cinder's database goes with the old root disk:
recover or wipe those volumes on purpose before Kolla runs again.

**Creating the OpenStack nodes** (step 6d-1, ADR-0041):
1. **Right before the apply, on `insa`** (read-only):
   * `virsh -c qemu:///system domstate linux2024` shows `shut off`;
   * `sudo lvs -o lv_attr vg_akasha/lv_cinder` shows no `o` (not open), and `sudo blkid -p
     /dev/vg_akasha/lv_cinder` exits with 2 (blank, before P2);
   * `grep MemAvailable /proc/meminfo`;
   * `/sys/fs/cgroup/machine.slice/machine-akasha.slice/cpuset.cpus.effective` covers 0-15.
2. **The plan** may only add `module.os_node[...]` resources: 12, plus one local
   `libvirt_cloudinit_disk` per existing VM if the laptop's temporary directory was cleared
   (A23). It must change and destroy nothing. Anything touching router, core or bastion would
   restart them: stop.
3. **After the apply, on `insa`:**
   * `sudo journalctl -k --since -10min | grep -i 'apparmor.*denied'` prints nothing;
   * `sudo pvs -a` still shows only the host's partition;
   * `ls -lL /dev/vg_akasha/lv_cinder` stays `root:disk`: libvirt relabels QEMU's private
     `/dev`, not the host's (ADR-0041);
   * `virsh -c qemu:///system vcpupin os-cmp01` shows the 1:1 pins.
4. **Memory stop rule until the RAM gate (6d-2):** if `MemAvailable` falls below 3 GiB or the
   host starts swapping in (`vmstat 5`, column `si`), shut a compute down
   (`virsh -c qemu:///system shutdown os-cmp02`) and report it.

1. Record what must come back: `virsh -c qemu:///system dumpxml <vm>`, the VM's managed files,
   and the length of its serial log (runbook `lab-vms.md`, "Add a lab VM").
2. Make an off-AWS copy of the state.
3. Destroy through a saved plan, so that what you read is what runs. The confirmation prompt
   of `tofu destroy` says "destroy all resources" even with `-target`: judge by the list.
   Expect `libvirt_domain.this`, `libvirt_volume.root`, `libvirt_volume.seed` and possibly
   `libvirt_cloudinit_disk.seed` (it is only in the state while its ISO is still in the
   laptop's temporary directory), all under `module.<vm>.`, and nothing else.

   ```bash
   tofu plan -destroy -target=module.<vm> -no-color -out=destroy.plan 2>&1 | grep -E '^  # |^Plan:|Error'
   tofu apply -no-color destroy.plan; rm -f destroy.plan
   ```

4. Check that nothing is left, then copy the state again. A VM with a data disk (ADR-0038)
   keeps it: for `core`, `core-data.qcow2` stays in `vol-list` and in the pool directory.

   ```bash
   ssh -t -o LogLevel=error insa 'virsh -c qemu:///system list --all; virsh -c qemu:///system vol-list akasha; sudo ls -la /var/lib/libvirt/akasha/pool'
   ```

5. `tofu plan -out=l0.plan` (only `module.<vm>.` resources to add), `tofu apply l0.plan`, then
   a second plan with no change. Copy the state.
6. Check the new host key (runbook `lab-vms.md`), and run the VM's playbook twice.

Paste only filtered output (`grep` as above): a full plan prints the SSH key's comment in the
user-data, and `aws s3 cp` prints the bucket name unless it is given `--only-show-errors`.

**A23 drill** (provider 0.9.9 keeps the cloud-init ISO in the laptop's temp directory): delete
`${TMPDIR:-/tmp}/terraform-provider-libvirt-cloudinit/`, run `tofu plan`: it may recreate the
`libvirt_cloudinit_disk` (local only) but must not replace a volume nor update a domain.

## Checks of the first run (step 6a)

```bash
. ~/akasha-private/aws-l0-state.env; s=$(umask 077; mktemp -p ~/akasha-private)
aws s3api get-object --bucket "$BUCKET" --key l0/terraform.tfstate "$s" >/dev/null
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(sorted(d), sorted(d['meta']))" "$s"
# ['encrypted_data', 'encryption_version', 'lineage', 'meta', 'serial'] ['l0-passphrase', 'l0-pbkdf2']
rm -f "$s"
```

Only `lineage` (the state's identifier), `serial` (its write counter) and the key-provider
metadata (pbkdf2 salt and parameters) are in clear.

Lock: in terminal 1 run `tofu console` (it holds the state lock until you leave it); in
terminal 2, `tofu plan` must stop with `Error acquiring the state lock`. Leave the console
with `exit`.

## Off-AWS copy after every apply

```bash
. ~/akasha-private/aws-l0-state.env
aws s3 cp "s3://$BUCKET/l0/terraform.tfstate" \
  ~/akasha-private/backups/l0-terraform.tfstate.$(date -u +%Y%m%dT%H%M%SZ)
```

The copy is the encrypted object (never the output of `tofu state pull`, which is
decrypted). It is still on the laptop: copy it to another medium from time to time.

## Provider supply chain

The OpenTofu registry has no GPG key for `dmacvicar/libvirt`, so `tofu init` prints
"Signature validation was skipped". On 2026-11-18 the 0.9.9 release was checked by hand: its
`SHA256SUMS` carries a good signature from Duncan Mac-Vicar (key
`F6D3 7375 0D6F 5983 E706 34DC 0833 E38C 51E7 4D26`, published on the Terraform registry), and
all 13 `zh:` hashes of `.terraform.lock.hcl` match that file. Repeat this check whenever the
provider version changes.

## Lost or damaged state

Drilled on 2026-11-27 (open question A23, ADR-0031 Updates).

**First choice: restore a copy.** Copies of the state, all encrypted with the passphrase `l0`:
1. the bucket's own versions (180 days or 100 versions; listing and reading old versions needs
   `akasha-admin`);
2. the off-AWS copies in `~/akasha-private/backups/` (section above);
3. those copies inside the restic repository `laptop` (runbook `backups.md`, "Restore").

Take the copy with the highest `serial` (`jq .serial <file>`: the envelope is not encrypted).
Then prove it, without touching anything, in a git-ignored directory of the repository. mise
and uv only find the pinned tools from inside the repository.

```bash
cd ~/Documents/dev/Projets/akasha && D=infra/opentofu/.terraform/drill && L=infra/opentofu/live/l0-host
mkdir -p $D/live/l0-host && cp -r infra/opentofu/modules infra/opentofu/scripts $D/ && cp -r $L/templates $D/live/l0-host/
cp $L/*.tf $L/images.json $L/.terraform.lock.hcl $D/live/l0-host/ && rm $D/live/l0-host/backend.tf   # local state
cp <copy> $D/live/l0-host/terraform.tfstate
export TF_VAR_ssh_public_key="$(cat ~/.ssh/id_ed25519.pub)"
tofu -chdir=$D/live/l0-host init -input=false && tofu -chdir=$D/live/l0-host plan
rm -rf $D
```

The plan must only create `libvirt_cloudinit_disk.seed` for each VM (the ISOs are local
temporary files, never read again by a running VM), with 0 to change and 0 to destroy. Then,
as `akasha-l0`, put the copy back. The bucket keeps the replaced version.

```bash
aws s3 cp --only-show-errors <copy> "s3://$BUCKET/l0/terraform.tfstate"
```

Then run `tofu plan` in the real stack: it shows the same.

**Last resort: rebuild the state by import**, when no copy is left.
`uv run --locked python infra/opentofu/scripts/l0_imports.py > infra/opentofu/live/l0-host/imports.tf`
reads libvirt on `insa` (read-only `virsh`) and writes 21 import blocks (pool, volumes, domains).
With provider 0.9.9 this is **not clean** (drill of 2026-11-27): the plan imports everything but
also updates all 21 resources. libvirt reports every detail it fills in (device aliases, PCI
addresses, timestamps), and the configuration has none of them.
* A volume or pool update fails ("Update Not Supported").
* A domain update shuts the VM down, redefines it and starts it.

Use it only in a maintenance window, VM by VM (`-target`), after reading the plan. Delete
`imports.tf` once the state is back.

## Rotate the passphrase

Add a second chain (`external "passphrase_v2"` calling the script with `l0-v2`, a `pbkdf2`
and an `aes_gcm` method with new aliases), point `state` and `plan` at the new method with
`fallback { method = method.aes_gcm.l0 }`, run `--init l0-v2`, then a plan and an apply: the
state is re-encrypted with the new key. Then remove the old chain and its keyring entry.

## Roll back (step 6a: empty state)

As `akasha-admin`: delete the object `l0/terraform.tfstate` (all versions) from the bucket.
In the keyring (Seahorse, "Passwords and Keys"): delete `akasha-opentofu` / `l0`.
