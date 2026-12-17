"""17 Dec: the laptop's daily check commits its log (and deployed copies) without pushing, so main diverged from
GitHub and the hourly `git pull --ff-only` failed every hour from 16 Dec 14:24. git_pull now merges GitHub in when the
laptop-only commits hold nothing but the check log or files already equal to GitHub's; a real local fix blocks it."""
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
class DivergedPull(unittest.TestCase):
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
        # GitHub moves on (a new build) ...
        write(self.origin, "jh/__init__.py", 'BUILD = "2"\n')
        git(self.origin, "commit", "-q", "-am", "build 2")
        self.github = git(self.origin, "rev-parse", "HEAD")

    def tearDown(self):
        self.d.cleanup()

    def laptop_commits(self, files):
        for rel, text in files.items():
            write(self.laptop, rel, text)
        git(self.laptop, "add", "-A")
        git(self.laptop, "commit", "-q", "-m", "Laptop check")

    def read(self, rel):
        with open(os.path.join(self.laptop, rel)) as f:
            return f.read()

    def test_log_only_commit_merges_github_in(self):
        self.laptop_commits({"docs/DAILY_CHECK_LOG.md": "# log\n17 Dec: ok\n"})
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertTrue(changed, note)
        self.assertEqual(self.read("jh/__init__.py"), 'BUILD = "2"\n')
        self.assertIn("17 Dec: ok", self.read("docs/DAILY_CHECK_LOG.md"))
        git(self.laptop, "merge-base", "--is-ancestor", self.github, "HEAD")

    def test_committed_deploy_copy_equal_to_github_merges(self):
        self.laptop_commits({"jh/__init__.py": 'BUILD = "2"\n', "docs/DAILY_CHECK_LOG.md": "# log\nx\n"})
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertTrue(changed, note)
        self.assertEqual(self.read("jh/__init__.py"), 'BUILD = "2"\n')

    def test_real_local_fix_blocks_the_merge(self):
        self.laptop_commits({"jh/watch.py": "local fix\n"})
        before = git(self.laptop, "rev-parse", "HEAD")
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertFalse(changed)
        self.assertIn("jh/watch.py", note)
        self.assertEqual(git(self.laptop, "rev-parse", "HEAD"), before)
        self.assertEqual(self.read("jh/__init__.py"), 'BUILD = "1"\n')

    def test_uncommitted_deploy_copy_equal_to_github_does_not_block(self):
        self.laptop_commits({"docs/DAILY_CHECK_LOG.md": "# log\ny\n"})
        write(self.laptop, "jh/__init__.py", 'BUILD = "2"\n')       # a deploy copied the new build in
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertTrue(changed, note)
        self.assertEqual(git(self.laptop, "status", "--porcelain"), "")

    def test_conflicting_log_aborts_cleanly(self):
        write(self.origin, "docs/DAILY_CHECK_LOG.md", "# log\ngithub line\n")
        git(self.origin, "commit", "-q", "-am", "log on github")
        self.laptop_commits({"docs/DAILY_CHECK_LOG.md": "# log\nlaptop line\n"})
        before = git(self.laptop, "rev-parse", "HEAD")
        changed, note = selfupdate.git_pull(root=self.laptop)
        self.assertFalse(changed)
        self.assertEqual(git(self.laptop, "rev-parse", "HEAD"), before)
        self.assertEqual(git(self.laptop, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
