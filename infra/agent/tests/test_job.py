import io
import os
import stat
import tarfile
import tempfile
import unittest

from akasha_agent import job


def tarball(entries):
    """A gzip tar from (name, kind, payload): kind "file", "dir", "symlink" or "hardlink"."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind in ("symlink", "hardlink"):
                info.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
                info.linkname = payload
                tar.addfile(info)
            else:
                data = payload.encode()
                info.size = len(data)
                info.mode = 0o600
                tar.addfile(info, io.BytesIO(data))
    buffer.seek(0)
    return buffer


class Extract(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_commit_tree(self):
        root = job.extract(tarball([("org-repo-abc/", "dir", None), ("org-repo-abc/a/b.tf", "file", "x")]), self.dir)
        self.assertEqual(root, os.path.join(self.dir, "org-repo-abc"))
        path = os.path.join(root, "a", "b.tf")
        with open(path) as file:
            self.assertEqual(file.read(), "x")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)

    def test_refused(self):
        cases = {
            "parent": [("org-repo-abc/../escape", "file", "x")],
            "absolute": [("/etc/escape", "file", "x")],
            "link out": [("org-repo-abc/l", "symlink", "/etc/passwd")],
            "link up": [("org-repo-abc/l", "symlink", "../../outside")],
            "hard link out": [("org-repo-abc/h", "hardlink", "/etc/passwd")],
        }
        for name, entries in cases.items():
            with self.assertRaises((tarfile.TarError, job.JobError), msg=name):
                job.extract(tarball(entries), tempfile.mkdtemp())

    def test_two_roots(self):
        with self.assertRaises(job.JobError):
            job.extract(tarball([("a/x", "file", "1"), ("b/y", "file", "2")]), self.dir)

    def test_size_and_count_capped(self):
        many = [(f"top/{index}", "file", "") for index in range(job.MAX_MEMBERS + 1)]
        with self.assertRaises(job.JobError):
            job.extract(tarball(many), self.dir)
        original, job.MAX_TREE = job.MAX_TREE, 3
        try:
            with self.assertRaises(job.JobError):
                job.extract(tarball([("top/a", "file", "1234")]), self.dir)
        finally:
            job.MAX_TREE = original


LOCK = '''provider "registry.opentofu.org/terraform-provider-openstack/openstack" {
  version     = "3.5.1"
  constraints = "3.5.1"
}
'''


class Mirror(unittest.TestCase):
    def test_locked_packages(self):
        self.assertEqual(job.locked_packages(LOCK, "/m"), [
            "/m/registry.opentofu.org/terraform-provider-openstack/openstack/"
            "terraform-provider-openstack_3.5.1_linux_amd64.zip"])

    def test_only_mirrored_providers_may_change(self):
        allowed = {"registry.opentofu.org/terraform-provider-openstack/openstack"}
        self.assertEqual(job.refused_providers(LOCK, allowed), [])
        added = LOCK + 'provider "registry.opentofu.org/hashicorp/external" {\n  version     = "2.3.5"\n}\n'
        self.assertEqual(job.refused_providers(added, allowed), ["registry.opentofu.org/hashicorp/external"])

    def test_lock_file_in_another_form_refused(self):
        allowed = {"registry.opentofu.org/terraform-provider-openstack/openstack"}
        for name, extra in {
            "other host": 'provider "registry.example.com/evil/thing" {\n  version     = "1.0.0"\n}\n',
            "indented": '  provider "registry.opentofu.org/evil/x" {\n  version     = "1.0.0"\n}\n',
            "after a comment": '/* x */ provider "registry.opentofu.org/evil/x" {\n  version = "1"\n}\n',
            "identifier label": 'provider evil {\n  version     = "1.0.0"\n}\n',
            "other spacing": 'provider  "registry.opentofu.org/evil/x" {\n  version     = "1.0.0"\n}\n',
        }.items():
            with self.assertRaises(job.JobError, msg=name):
                job.refused_providers(LOCK + extra, allowed)

    def test_versions_tf_is_generated(self):
        text = job.versions_tf({"registry.opentofu.org/terraform-provider-openstack/openstack"})
        self.assertIn('p0 = { source = "registry.opentofu.org/terraform-provider-openstack/openstack" }', text)

    def test_mirrored_providers(self):
        mirror = tempfile.mkdtemp()
        os.makedirs(os.path.join(mirror, "registry.opentofu.org", "terraform-provider-openstack", "openstack"))
        self.assertEqual(job.mirrored_providers(mirror),
                         {"registry.opentofu.org/terraform-provider-openstack/openstack"})
        self.assertEqual(job.mirrored_providers(os.path.join(mirror, "none")), set())


class Command(unittest.TestCase):
    def setUp(self):
        sandbox = job.Sandbox("/usr/local/bin/tofu", "/etc/akasha/tofurc", "https://core.akasha.internal:8200",
                              "eu-west-3", ("127.0.0.53/32", "10.10.0.12/32", "10.10.0.101/32", "52.95.154.0/23"),
                              "300M", 780, ("/etc/akasha/runner-approle", "/run/akasha-agent"))
        self.argv = job.command("akasha-job-l2-7-abc-1", sandbox, "/w/src/stack", "/run/a/x")
        self.props = [item.split("=", 1)[1] for item in self.argv if item.startswith("--property=")]

    def test_network_and_limits(self):
        self.assertIn("IPAddressDeny=any", self.props)
        self.assertIn("IPAddressAllow=127.0.0.53/32 10.10.0.12/32 10.10.0.101/32 52.95.154.0/23", self.props)
        self.assertIn("InaccessiblePaths=-/etc/akasha/runner-approle -/run/akasha-agent -/run/dbus", self.props)
        for expected in ("DynamicUser=yes", "ProtectSystem=strict", "ProtectProc=invisible", "NoNewPrivileges=yes",
                         "MemoryMax=300M", "RuntimeMaxSec=780", "PrivateTmp=yes", "TasksMax=512", "LimitFSIZE=256M",
                         "StateDirectory=akasha-job/akasha-job-l2-7-abc-1"):
            self.assertIn(expected, self.props)

    def test_secrets_only_as_credentials(self):
        joined = " ".join(self.argv)
        for name in job.SECRETS + (job.BACKEND,):
            self.assertIn(f"LoadCredential={name}:/run/a/x/{name}", self.props)
            self.assertNotIn(f"--setenv={name}=", joined)
        self.assertNotIn("BACKEND=", joined)

    def test_token_without_reauthentication(self):
        self.assertIn("--setenv=OS_ALLOW_REAUTH=false", self.argv)

    def test_script_is_fixed(self):
        self.assertEqual(self.argv[-1], job.SCRIPT)
        self.assertIn("-lock=false", job.SCRIPT)
        self.assertIn("-lockfile=readonly", job.SCRIPT)

    def test_main_scripts(self):
        self.assertNotIn("-lock=false", job.MAIN_SCRIPT)  # main's plan locks the state
        self.assertIn('-out="$out/plan.tfplan"', job.MAIN_SCRIPT)
        for script in (job.MAIN_SCRIPT, job.APPLY_SCRIPT):
            self.assertIn("-lockfile=readonly", script)
        self.assertIn(f"tofu apply -input=false -no-color -lock-timeout=5m {job.APPLY_PLAN} ", job.APPLY_SCRIPT)
        self.assertNotIn("-auto-approve", job.APPLY_SCRIPT)  # a saved plan only
        argv = job.command("u", job.Sandbox("/t", "/c", "https://b", "r", (), "300M", 2700, ()), "/s", "/r",
                           job.APPLY_SCRIPT)
        self.assertEqual(argv[-1], job.APPLY_SCRIPT)
        self.assertIn("--property=RuntimeMaxSec=2700", argv)
        self.assertNotIn("--property=KillSignal=SIGINT", argv)
        argv = job.command("u", job.Sandbox("/t", "/c", "https://b", "r", (), "300M", 2700, ()), "/s", "/r",
                           job.APPLY_SCRIPT, graceful=True)
        self.assertIn("--property=KillSignal=SIGINT", argv)  # OpenTofu's interrupt: the state written
        self.assertIn(f"--property=TimeoutStopSec={job.STOP_SECONDS}", argv)

    def test_file_mode_despite_the_umask(self):
        directory = tempfile.mkdtemp()
        old = os.umask(0o077)  # the agent's
        try:
            job.write_private(os.path.join(directory, "plan"), b"x", 0o644)
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(directory, "plan")).st_mode), 0o644)

    def test_credentials_are_root_only(self):
        directory = os.path.join(tempfile.mkdtemp(), "c")
        job.write_credentials(directory, {name: "v" for name in job.SECRETS + (job.BACKEND,)})
        self.assertEqual(stat.S_IMODE(os.stat(directory).st_mode), 0o700)
        for name in job.SECRETS + (job.BACKEND,):
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(directory, name)).st_mode), 0o600)


class Outputs(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.secret = os.path.join(tempfile.mkdtemp(), "secret-id")
        with open(self.secret, "w") as file:
            file.write("do-not-publish")

    def write(self, name, text):
        with open(os.path.join(self.state, name), "w") as file:
            file.write(text)

    def test_planned(self):
        self.assertEqual(job.read_outputs(self.state), ("no output", None, None))
        self.write("plan.exit", "2\n")
        self.write("plan.json", '{"resource_changes": []}')
        self.assertEqual(job.read_outputs(self.state), (None, {"resource_changes": []}, 2))

    def test_malformed_plan_is_the_plans_failure(self):
        self.write("plan.exit", "2")
        for text in ("[1]", '{"resource_changes": 3}', "[" * 100000 + "]" * 100000, "{"):
            self.write("plan.json", text)
            self.assertEqual(job.read_outputs(self.state), ("unreadable output", None, None), msg=text[:20])

    def test_failed_steps(self):
        self.write("failed", "init\n")
        self.assertEqual(job.read_outputs(self.state), ("init", None, None))
        self.write("failed", "anything the job wants to say")
        self.assertEqual(job.read_outputs(self.state), ("unknown", None, None))

    def test_links_fifos_and_size_refused(self):
        os.symlink(self.secret, os.path.join(self.state, "failed"))
        self.assertEqual(job.read_outputs(self.state), ("no output", None, None))
        os.symlink(self.secret, os.path.join(self.state, "plan.json"))
        self.write("plan.exit", "0")
        self.assertEqual(job.read_outputs(self.state), ("no output", None, None))
        os.mkfifo(os.path.join(self.state, "fifo"))
        self.assertIsNone(job.read_regular(os.path.join(self.state, "fifo"), 10))
        self.write("big", "x" * 11)
        self.assertIsNone(job.read_regular(os.path.join(self.state, "big"), 10))
        self.write("one", "x")
        os.link(os.path.join(self.state, "one"), os.path.join(self.state, "two"))
        self.assertIsNone(job.read_regular(os.path.join(self.state, "one"), 10))

    def test_applied(self):
        self.assertEqual(job.read_applied(self.state), ("no output", None))
        self.write("apply.log", "...\nApply complete! Resources: 0 added, 1 changed, 0 destroyed.\n")
        self.assertEqual(job.read_applied(self.state), (None, "Applied: 0 added, 1 changed, 0 destroyed."))
        self.write("apply.log", "Apply complete! Resources: 0 added, 0 changed, 0 destroyed, 1 forgotten.\n")
        self.assertEqual(job.read_applied(self.state)[1], "Applied: 0 added, 0 changed, 0 destroyed, 1 forgotten.")
        self.write("apply.log", "Apply complete! Resources: <b>`x`</b>.\n")  # not tofu's line
        self.assertEqual(job.read_applied(self.state), ("no output", None))
        self.write("failed", "apply")
        self.assertEqual(job.read_applied(self.state), ("apply", None))

    def test_take_plan(self):
        target = os.path.join(tempfile.mkdtemp(), "l2.tfplan")
        self.assertIsNone(job.take_plan(self.state, target))
        self.write(job.PLAN_FILE, "encrypted")
        self.assertEqual(job.take_plan(self.state, target), job.sha256(b"encrypted"))
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)
        self.assertEqual(job.digest(target), job.sha256(b"encrypted"))
        with self.assertRaises(FileExistsError):  # never over an existing file or through a link
            job.take_plan(self.state, target)
        os.unlink(target)
        os.symlink(self.secret, os.path.join(self.state, "linked"))
        os.replace(os.path.join(self.state, "linked"), os.path.join(self.state, job.PLAN_FILE))
        self.assertIsNone(job.take_plan(self.state, target))

    def test_keep_copies_known_regular_files_only(self):
        self.write("plan.txt", "text")
        self.write("plan.json", "{}")  # values in clear: not kept
        self.write("other", "x")
        os.symlink(self.secret, os.path.join(self.state, "plan.log"))
        target = os.path.join(tempfile.mkdtemp(), "kept")
        job.keep(self.state, target)
        self.assertEqual(sorted(os.listdir(target)), ["plan.txt"])
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o700)


class Summary(unittest.TestCase):
    def test_changes(self):
        plan = {"resource_changes": [
            {"address": "a.new", "change": {"actions": ["create"]}},
            {"address": "a.mod", "change": {"actions": ["update"]}},
            {"address": "a.gone", "change": {"actions": ["delete"]}},
            {"address": "a.swap", "change": {"actions": ["delete", "create"]}},
            {"address": "a.kept", "change": {"actions": ["forget"]}},
            {"address": "a.same", "change": {"actions": ["no-op"]}},
            {"address": 'a.x["`evil`"]', "change": {"actions": ["create"]}},
            {"address": "data.x", "change": {"actions": ["read"]}}]}
        title, summary = job.summarize(plan, 2)
        self.assertEqual(title, "Plan: 3 to add, 1 to change, 2 to destroy, 1 to forget.")
        for line in ("+ a.new", "~ a.mod", "- a.gone", "-/+ a.swap", "! a.kept"):
            self.assertIn(line, summary)
        self.assertNotIn("a.same", summary)
        self.assertEqual(summary.count("`"), 6)  # the code fence only: backticks of keys are replaced

    def test_malformed_resources_skipped(self):
        plan = {"resource_changes": [1, {"change": []}, {"change": {"actions": "create"}},
                                     {"address": ["x"], "change": {"actions": ["create"]}}]}
        self.assertEqual(job.summarize(plan, 2)[0], "Plan: 1 to add, 0 to change, 0 to destroy.")

    def test_every_action_listed(self):
        plan = {"resource_changes": [
            {"address": "a.forget_create", "change": {"actions": ["forget", "create"]}},
            {"address": "a.imported", "change": {"actions": ["no-op"], "importing": {"id": "x"}}},
            {"address": "a.odd", "change": {"actions": ["something-new"]}},
            {"address": "a.same", "change": {"actions": ["no-op"]}},
            {"address": "a.read", "change": {"actions": ["read"]}}],
            "output_changes": {"o": {"actions": ["update"]}}}
        title, summary = job.summarize(plan, 2)
        self.assertEqual(title, "Plan: 1 to import, 1 to add, 0 to change, 0 to destroy, 1 to forget.")
        for line in ("!/+ a.forget_create", "<= a.imported (import)", "? a.odd", "Outputs change too."):
            self.assertIn(line, summary)
        self.assertNotIn("a.same", summary)
        self.assertNotIn("a.read", summary)

    def test_no_changes_and_outputs(self):
        self.assertEqual(job.summarize({"resource_changes": []}, 0), ("No changes.", "No changes."))
        self.assertEqual(job.summarize({"resource_changes": []}, 2)[0], "Changes to outputs only.")


if __name__ == "__main__":
    unittest.main()
