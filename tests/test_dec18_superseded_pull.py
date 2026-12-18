"""18 Dec: the 17 Dec laptop check committed deployed build 2026-12-16.1 files; GitHub then shipped 17.1, so those
files no longer equalled GitHub's head and every hourly pull stopped with "laptop-only changes not on GitHub:
jh/__init__.py, web/app.js". A laptop file whose content GitHub itself had earlier is an old deploy copy: GitHub's
newer version wins and the laptop log is kept. A version GitHub never had still blocks."""
import os
import shutil
import subprocess
import tempfile
import unittest

from jh import selfupdate

GIT = shutil.which("git")


def git(cwd, *a):
    r = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@e", *a], cwd=cwd, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


@unittest.skipUnless(GIT, "git not installed")
class SupersededDeployCopy(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.origin = os.path.join(self.d.name, "origin")
        self.laptop = os.path.join(self.d.name, "laptop")
        os.mkdir(self.origin)
        git(self.origin, "init", "-q", "-b", "main")
        write(self.origin, "jh/__init__.py", 'BUILD = "1"\n')
        write(self.origin, "docs/DAILY_CHECK_LOG.md", "# log\n")
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", "one")
        git(self.d.name, "clone", "-q", self.origin, self.laptop)
        for k, v in (("user.name", "Laptop"), ("user.email", "l@e")):
            git(self.laptop, "config", k, v)
        write(self.origin, "jh/__init__.py", 'BUILD = "2"\n')
        git(self.origin, "commit", "-q", "-am", "build 2")

    def tearDown(self):
        self.d.cleanup()

    def laptop_commits(self, files):
        for rel, text in files.items():
            write(self.laptop, rel, text)
        git(self.laptop, "add", "-A")
        git(self.laptop, "commit", "-q", "-m", "Laptop check")

    def github_build_3(self):
        write(self.origin, "jh/__init__.py", 'BUILD = "3"\n')
        git(self.origin, "commit", "-q", "-am", "build 3")
        return git(self.origin, "rev-parse", "HEAD")

    def read(self, rel):
        with open(os.path.join(self.laptop, rel)) as f:
            return f.read()

    def test_old_build_copy_then_newer_github_build_merges(self):
        self.laptop_commits({"jh/__init__.py": 'BUILD = "2"\n', "docs/DAILY_CHECK_LOG.md": "# log\n17 Dec\n"})
        github = self.github_build_3()
        write(self.laptop, "jh/__init__.py", 'BUILD = "3"\n')       # a deploy copied build 3 in
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertTrue(changed, note)
        self.assertEqual(self.read("jh/__init__.py"), 'BUILD = "3"\n')
        self.assertIn("17 Dec", self.read("docs/DAILY_CHECK_LOG.md"))
        git(self.laptop, "merge-base", "--is-ancestor", github, "HEAD")
        self.assertEqual(git(self.laptop, "status", "--porcelain"), "")

    def test_version_github_never_had_still_blocks(self):
        self.laptop_commits({"jh/__init__.py": 'BUILD = "local"\n'})
        self.github_build_3()
        before = git(self.laptop, "rev-parse", "HEAD")
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertFalse(changed)
        self.assertIn("jh/__init__.py", note)
        self.assertEqual(git(self.laptop, "rev-parse", "HEAD"), before)
        self.assertEqual(git(self.laptop, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
