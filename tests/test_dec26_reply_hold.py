"""26 Dec: "position is on hold" and "X experience is mandatory" read as a no, not a call or 'other'."""
import unittest

from jh import replies


class HoldMandatoryTests(unittest.TestCase):
    def test_on_hold_beats_connect_with_you(self):
        t = ("Hi Akshay, Thanks for showing interest in Kriit Technologies Pvt. Ltd., but as of now the CLM position "
             "is on hold so once hiring starts, I'll connect with you.")
        self.assertEqual(replies.classify("Re: CPQ role", t), "rejection")

    def test_experience_mandatory(self):
        t = "Thanks for reaching out. Non-profit cloud experience is mandatory. Thanks & Regards Khalil"
        self.assertEqual(replies.classify("Re: NPC contract", t), "rejection")

    def test_real_call_request_unchanged(self):
        self.assertEqual(replies.classify("Re: role", "Can we connect on a call tomorrow? Share your number."),
                         "call_request")

    def test_hold_on_is_not_on_hold(self):
        self.assertNotEqual(replies.classify("Re: role", "Please hold on, I will call you in 10 minutes."),
                            "rejection")

    def test_reclass_key_bumped(self):
        self.assertEqual(replies.RECLASS_KEY, "replies_reclass_v2")


if __name__ == "__main__":
    unittest.main()
