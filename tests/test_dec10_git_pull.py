"""10 Dec: the laptop's main has no upstream ("There is no tracking information"), and deploys leave copies of
files GitHub already has. git_pull names origin/<branch> and clears only copies equal to the incoming version."""
import os
import subprocess
import tempfile
import unittest

from jh import selfupdate


class Fake:
    def __init__(self, root, first_err="", same=True, tracked=True):
        self.root, self.first_err, self.same, self.tracked = root, first_err, same, tracked
        self.calls, self.pulls = [], 0
        self.heads = iter(["a" * 40, "b" * 40])

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        cmd, out, rc, err = argv[1], "", 0, ""
        if cmd == "rev-parse" and "--verify" in argv:
            out = "a" * 40          # 14 Dec: HEAD exists (not an unborn branch)
        elif cmd == "rev-parse":
            out = next(self.heads)
        elif cmd == "symbolic-ref":
            out = "main\n"
        elif cmd == "pull":
            self.pulls += 1
            if self.pulls == 1 and self.first_err:
                rc, err = 1, self.first_err
        elif cmd == "diff":
            out = "jh/engine.py\0"
        elif cmd == "ls-tree":
            if argv[2] == "FETCH_HEAD":
                out = "100644 blob 1111\tjh/engine.py\n"
            else:
                out = "100644 blob 0000\tjh/engine.py\n" if self.tracked else ""
        elif cmd == "hash-object":
            out = "1111\n" if self.same else "2222\n"
        return subprocess.CompletedProcess(argv, rc, out, err)


class GitPullNoUpstream(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        os.mkdir(os.path.join(self.d.name, ".git"))
        os.mkdir(os.path.join(self.d.name, "jh"))
        with open(os.path.join(self.d.name, "jh", "engine.py"), "w") as f:
            f.write("x")

    def tearDown(self):
        self.d.cleanup()

    def test_pulls_origin_branch_explicitly(self):
        run = Fake(self.d.name)
        self.assertEqual(selfupdate.git_pull(root=self.d.name, run=run), (True, "b" * 8))
        self.assertIn(["git", "pull", "--ff-only", "--quiet", "origin", "main"], run.calls)

    def test_deployed_copy_equal_to_github_is_restored_then_pulled(self):
        run = Fake(self.d.name, first_err="error: Your local changes to the following files would be overwritten by merge")
        self.assertEqual(selfupdate.git_pull(root=self.d.name, run=run), (True, "b" * 8))
        self.assertIn(["git", "checkout", "HEAD", "--", "jh/engine.py"], run.calls)
        self.assertEqual(run.pulls, 2)

    def test_other_local_edit_is_never_touched(self):
        run = Fake(self.d.name, first_err="error: Your local changes ... would be overwritten by merge", same=False)
        changed, note = selfupdate.git_pull(root=self.d.name, run=run)
        self.assertFalse(changed)
        self.assertIn("would be overwritten", note)
        self.assertFalse(any(c[1] == "checkout" for c in run.calls))
        self.assertEqual(run.pulls, 1)

    def test_new_file_copied_in_is_removed_when_equal(self):
        run = Fake(self.d.name, first_err="error: The following untracked working tree files would be overwritten by merge",
                   tracked=False)
        self.assertEqual(selfupdate.git_pull(root=self.d.name, run=run), (True, "b" * 8))
        self.assertFalse(os.path.exists(os.path.join(self.d.name, "jh", "engine.py")))


if __name__ == "__main__":
    unittest.main()
