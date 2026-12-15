"""15 Dec: Akshay's ready-made resume (Downloads\\Akshay_Verma_Resume_FSL_v2.pdf) is used for every application."""
import os
import tempfile
import time
import unittest

from test_backend_helpers import TempData
from jh import config, engine, resume

PDF = b"%PDF-1.4\n" + b"x" * 4000 + b"\n%%EOF\n"


class FixedResume(TempData, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.dl = tempfile.mkdtemp()

    def _put(self, data=PDF):
        p = os.path.join(self.dl, resume.FIXED_NAME)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_adopted_from_downloads_and_copied_unchanged(self):
        self.assertEqual(resume.adopt_fixed(self.dl), "")          # nothing in Downloads yet: tailored as before
        self._put()
        path = resume.adopt_fixed(self.dl)
        self.assertTrue(path.startswith(str(config.data_dir())))
        self.assertEqual(config.load()["resume_pdf"], path)
        out = os.path.join(tempfile.mkdtemp(), "Akshay_Verma_Resume.pdf")
        self.assertEqual(resume.build_pdf({"headline": "ignored"}, out), os.path.realpath(out))
        with open(out, "rb") as f:
            self.assertEqual(f.read(), PDF)

    def test_newer_download_replaces_copy_and_own_choice_is_kept(self):
        self._put()
        path = resume.adopt_fixed(self.dl)
        time.sleep(0.01)
        newer = PDF + b"v3"
        src = self._put(newer)
        os.utime(src, (time.time() + 60, time.time() + 60))
        resume.adopt_fixed(self.dl)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), newer)
        other = os.path.join(self.dl, "other.pdf")
        with open(other, "wb") as f:
            f.write(PDF)
        raw = config.load()
        raw["resume_pdf"] = other
        config.save(raw)
        self.assertEqual(resume.adopt_fixed(self.dl), other)

    def test_tiny_or_missing_file_is_not_used(self):
        raw = config.load()
        raw["resume_pdf"] = os.path.join(self.dl, "missing.pdf")
        config.save(raw)
        self.assertEqual(resume.fixed_pdf(), "")
        self._put(b"%PDF")
        self.assertEqual(resume.adopt_fixed(self.dl), raw["resume_pdf"])

    def test_prompt_says_resume_is_fixed(self):
        self._put()
        resume.adopt_fixed(self.dl)
        cfg = config.load()
        text = engine.compose_system_prompt("easy_apply", engine.lane_prompt_path("easy_apply"), prof_cfg=cfg)
        self.assertIn("Akshay_Verma_Resume_FSL_v2", text)


if __name__ == "__main__":
    unittest.main()
