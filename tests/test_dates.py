import datetime
import unittest

import helpers  # noqa: F401
from campaign_common import parse_date, parse_period

D = datetime.date
TODAY = D(2026, 12, 9)


class TestParsePeriod(unittest.TestCase):
    def check(self, text, start, end, today=TODAY):
        self.assertEqual(parse_period(text, today), (start, end), text)

    def test_full_with_year(self):
        self.check("2026年12月1日～12月28日", D(2026, 12, 1), D(2026, 12, 28))
        self.check("2026年12月1日〜12月31日", D(2026, 12, 1), D(2026, 12, 31))

    def test_year_rolls_over_in_end(self):
        self.check("2026年11月26日～2027年2月26日", D(2026, 11, 26), D(2027, 2, 26))
        self.check("12月31日〜1月5日", D(2026, 12, 31), D(2027, 1, 5))
        self.check("11月1日～1月31日", D(2026, 11, 1), D(2027, 1, 31))

    def test_weekday_in_parentheses(self):
        self.check("12月8日（火） ～ 12月21日（月）", D(2026, 12, 8), D(2026, 12, 21))
        self.check("12月1日(火)〜28日(月)", D(2026, 12, 1), D(2026, 12, 28))

    def test_with_times(self):
        self.check("2026年12月2日(水) 10:00 ～ 2026年12月25日(金) 10:59", D(2026, 12, 2), D(2026, 12, 25))

    def test_slash_and_dot(self):
        self.check("2026/12/1-2026/12/28", D(2026, 12, 1), D(2026, 12, 28))
        self.check("12/1～12/28", D(2026, 12, 1), D(2026, 12, 28))

    def test_year_omitted_uses_nearest_year(self):
        # 年末に見る1月の施策は来年
        self.check("1月5日～1月10日", D(2027, 1, 5), D(2027, 1, 10), today=D(2026, 12, 20))
        # 年明けに見る12月の施策は去年
        self.check("12月1日～12月28日", D(2026, 12, 1), D(2026, 12, 28), today=D(2027, 1, 3))

    def test_end_only_and_start_only(self):
        self.check("12月28日まで", None, D(2026, 12, 28))
        self.check("～12月28日", None, D(2026, 12, 28))
        self.check("12月1日から", D(2026, 12, 1), None)
        self.check("12月1日～", D(2026, 12, 1), None)

    def test_not_a_period(self):
        self.check("【常時販売】", None, None)
        self.check("12月1日", None, None)  # 単独の日付は期間かどうか分からない
        self.check("", None, None)

    def test_inconsistent_or_invalid_dates(self):
        self.check("2026年12月28日～2026年12月1日", None, None)
        self.check("2026年2月30日～3月5日", None, None)

    def test_fullwidth_digits(self):
        self.check("２０２６年１２月１日～１２月２８日", D(2026, 12, 1), D(2026, 12, 28))


class TestParseDate(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(parse_date("2026年12月1日", TODAY), D(2026, 12, 1))
        self.assertEqual(parse_date("12月1日(火)", TODAY), D(2026, 12, 1))
        self.assertIsNone(parse_date("日付なし", TODAY))


if __name__ == "__main__":
    unittest.main()
