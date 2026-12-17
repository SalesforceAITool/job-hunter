"""17 Dec: the laptop check committed deploy copies (laptop diverged from GitHub) and kept advising the second Gmail
account's app password for volume, which Google's policy forbids."""
import os
import unittest


class DoctorPrompt(unittest.TestCase):
    def test_commits_only_its_own_changes_and_never_advises_more_gmail(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "engine", "prompts", "doctor.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Never commit files you did not change yourself", text)
        self.assertIn("never advise adding another Gmail account or app password", text)


if __name__ == "__main__":
    unittest.main()
