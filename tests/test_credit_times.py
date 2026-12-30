"""Every time in a credit-* answer also comes as text, so an agent never converts it itself.

On 2026-12-31 an agent reported a due time a day early: scan.py gave it Unix seconds only.
"""
import copy
import os
import sys
import time
import unittest
from pathlib import Path

import credit_fixtures as fx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import credit_tx  # noqa: E402

DUE = 1798733386


class ReadableTimes(unittest.TestCase):
    def setUp(self):
        before = os.environ.get("TZ")
        self.addCleanup(self._zone, before)
        self._zone("Asia/Singapore")

    @staticmethod
    def _zone(name):
        if name is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = name
        time.tzset()

    def test_a_time_gets_its_text_beside_it(self):
        out = credit_tx.with_local_times({"due_at": DUE, "principal_usd": "5"})
        self.assertEqual(out, {"due_at": DUE, "due_at_local": "2027-01-01 00:09:46 UTC+08:00", "principal_usd": "5"})

    def test_the_offset_is_always_said(self):
        self._zone("UTC")
        self.assertEqual(credit_tx.with_local_times({"due_at": DUE})["due_at_local"], "2026-12-31 16:09:46 UTC+00:00")

    def test_nested_answers_and_text_numbers(self):
        out = credit_tx.with_local_times({"items": [{"due_at": str(DUE), "closed_at": None}],
                                          "bond": {"releasable_after": DUE}})
        self.assertEqual(out["items"][0]["due_at_local"], "2027-01-01 00:09:46 UTC+08:00")
        self.assertNotIn("closed_at_local", out["items"][0])
        self.assertEqual(out["bond"]["releasable_after_local"], "2027-01-01 00:09:46 UTC+08:00")

    def test_what_gets_signed_or_sent_is_untouched(self):
        answer = {**fx.eligibility(), "transaction": {"due_at": DUE}, "transactions": [{"expiry": DUE}]}
        before = copy.deepcopy(answer)
        self.assertEqual(credit_tx.with_local_times(answer), before)
        self.assertEqual(answer, before)

    def test_text_from_the_backend_never_stands_in_for_it(self):
        out = credit_tx.with_local_times({"due_at": DUE, "due_at_local": "2030-01-01", "retry_at": "soon",
                                          "retry_at_local": "now"})
        self.assertEqual(out["due_at_local"], "2027-01-01 00:09:46 UTC+08:00")
        self.assertNotIn("retry_at_local", out)

    def test_values_that_are_not_times_are_left_alone(self):
        for value in (0, -1, True, 1.5, 10 ** 30, "1e9", "", None, {"a": 1}):
            with self.subTest(value=value):
                self.assertNotIn("due_at_local", credit_tx.with_local_times({"due_at": value}))


if __name__ == "__main__":
    unittest.main()
