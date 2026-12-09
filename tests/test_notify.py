import unittest

import helpers  # noqa: F401
import notify


class TestNotify(unittest.TestCase):
    def base(self, **kw):
        s = {"new": {}, "ended": {}, "suspected": {}, "blocked": [], "list_failed": [], "errors": [], "streaks": {}, "detail_failed": {}}
        s.update(kw)
        return s

    def test_quiet_day_sends_nothing(self):
        self.assertIsNone(notify.build_message(self.base(new={"yoshinoya": 0})))

    def test_new_and_problem(self):
        title, body = notify.build_message(self.base(new={"yoshinoya": 2}, list_failed=["yoshinoya"], streaks={"yoshinoya": 2}))
        self.assertIn("キャンペーンポチ", title)
        self.assertIn("新キャンペーン 2件", title)
        self.assertIn("吉野家", body)

    def test_warning_for_hold(self):
        w = notify.build_warnings(self.base(suspected={"yoshinoya": {"count": 5, "threshold": 3, "consecutive_days": 3}}))
        self.assertEqual(len(w), 1)
        self.assertIn("要判断", w[0][0])


if __name__ == "__main__":
    unittest.main()
