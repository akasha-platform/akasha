import io
import os
import stat
import tarfile
import tempfile
import unittest

from akasha_agent import job


def tarball(entries):
    """A gzip tar from (name, kind, payload): kind "file", "dir" or "symlink" (payload = target)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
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
        self.assertEqual(open(path).read(), "x")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o644)

    def test_refused(self):
        cases = {
            "parent": [("org-repo-abc/../escape", "file", "x")],
            "absolute": [("/etc/escape", "file", "x")],
            "link out": [("org-repo-abc/l", "symlink", "/etc/passwd")],
            "link up": [("org-repo-abc/l", "symlink", "../../outside")],
        }
        for name, entries in cases.items():
            with self.assertRaises((tarfile.TarError, job.JobError), msg=name):
                job.extract(tarball(entries), tempfile.mkdtemp())

    def test_two_roots(self):
        with self.assertRaises(job.JobError):
            job.extract(tarball([("a/x", "file", "1"), ("b/y", "file", "2")]), self.dir)


class Mirror(unittest.TestCase):
    def test_locked_packages(self):
        lock = '''provider "registry.opentofu.org/terraform-provider-openstack/openstack" {
  version     = "3.5.1"
  constraints = "3.5.1"
}
provider "registry.example.com/evil/thing" {
  version = "1.0.0"
}'''
        self.assertEqual(job.locked_packages(lock, "/m"), [
            "/m/registry.opentofu.org/terraform-provider-openstack/openstack/"
            "terraform-provider-openstack_3.5.1_linux_amd64.zip"])


class Command(unittest.TestCase):
    def setUp(self):
        sandbox = job.Sandbox("/usr/local/bin/tofu", "/etc/akasha/tofurc", "https://core.akasha.internal:8200",
                              "eu-west-3", ("127.0.0.53/32", "10.10.0.12/32", "10.10.0.101/32", "52.95.154.0/23"),
                              "300M", 900)
        self.argv = job.command("akasha-job-l2-7-abc", sandbox, "/w/src/stack", "/w/backend.tfbackend", "/run/a/x")

    def test_network_and_limits(self):
        props = [item.split("=", 1)[1] for item in self.argv if item.startswith("--property=")]
        self.assertIn("IPAddressDeny=any", props)
        self.assertIn("IPAddressAllow=127.0.0.53/32 10.10.0.12/32 10.10.0.101/32 52.95.154.0/23", props)
        for expected in ("DynamicUser=yes", "ProtectSystem=strict", "ProtectProc=invisible", "NoNewPrivileges=yes",
                         "MemoryMax=300M", "RuntimeMaxSec=900", "PrivateTmp=yes"):
            self.assertIn(expected, props)

    def test_secrets_only_as_credentials(self):
        joined = " ".join(self.argv)
        for name in job.SECRETS:
            self.assertIn(f"--property=LoadCredential={name}:/run/a/x/{name}", self.argv)
            self.assertNotIn(f"--setenv={name}=", joined)

    def test_plan_without_lock(self):
        self.assertIn("-lock=false", self.argv[-1])
        self.assertIn("-lockfile=readonly", self.argv[-1])


class Summary(unittest.TestCase):
    def test_changes(self):
        plan = {"resource_changes": [
            {"address": "a.new", "change": {"actions": ["create"]}},
            {"address": "a.mod", "change": {"actions": ["update"]}},
            {"address": "a.gone", "change": {"actions": ["delete"]}},
            {"address": "a.swap", "change": {"actions": ["delete", "create"]}},
            {"address": "a.same", "change": {"actions": ["no-op"]}},
            {"address": "data.x", "change": {"actions": ["read"]}}]}
        title, summary = job.summarize(plan)
        self.assertEqual(title, "Plan: 2 to add, 1 to change, 2 to destroy.")
        for line in ("+ a.new", "~ a.mod", "- a.gone", "-/+ a.swap"):
            self.assertIn(line, summary)
        self.assertNotIn("a.same", summary)

    def test_no_changes(self):
        self.assertEqual(job.summarize({"resource_changes": []}), ("No changes.", "No changes."))


class Outputs(unittest.TestCase):
    def test_failed_and_planned(self):
        state = tempfile.mkdtemp()
        self.assertEqual(job.read_outputs(state), ("no output", None))
        with open(os.path.join(state, "plan.json"), "w") as file:
            file.write('{"resource_changes": []}')
        self.assertEqual(job.read_outputs(state), (None, {"resource_changes": []}))
        with open(os.path.join(state, "failed"), "w") as file:
            file.write("init\n")
        self.assertEqual(job.read_outputs(state), ("init", None))


if __name__ == "__main__":
    unittest.main()
