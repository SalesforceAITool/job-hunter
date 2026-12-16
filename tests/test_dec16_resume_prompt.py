"""16 Dec: Easy Apply/submit always upload resume_path; a resume 'dated today' is no proof (run 964, Centraprise)."""
import unittest
from pathlib import Path

P = Path(__file__).resolve().parents[1] / "engine" / "prompts"


class ResumePrompt(unittest.TestCase):
    def test_easy_apply_always_uploads_and_checks_name(self):
        t = (P / "easy_apply.md").read_text(encoding="utf-8")
        self.assertNotIn("should list **Akshay_Verma_Resume.pdf** dated today", t)
        self.assertIn("same file name as `resume_path`", t)
        self.assertIn("even when a resume dated today is already selected", t)

    def test_submit_always_uploads(self):
        t = (P / "submit.md").read_text(encoding="utf-8")
        self.assertIn("even if a resume dated today is already selected", t)


if __name__ == "__main__":
    unittest.main()
