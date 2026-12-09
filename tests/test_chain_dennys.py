"""デニーズのテスト(fixture は 2026-12-09 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import dennys as t

LIST = (FIXTURES / "dennys-campaign.html").read_text(encoding="utf-8")
KIDS = (FIXTURES / "dennys-detail-kids50.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


def getter(calls):
    def g(url):
        calls.append(url)
        return LIST if url == t.LIST_URL else KIDS
    return g


class TestParseList(unittest.TestCase):
    def test_items_skip_commented_out(self):
        es = t.parse_list(LIST)
        self.assertEqual([e["id"] for e in es], ["menu-winter", "menu-wellness", "menu-kanzenmeshi", "sp-type", "kids50"])
        self.assertNotIn("morning-lp", [e["id"] for e in es])        # HTMLコメントで外されているLP
        self.assertNotIn("anniversary-quality", [e["id"] for e in es])

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            t.parse_list("<html><body>メンテナンス中</body></html>")
        self.assertEqual(t.parse_list('<ul class="contents-list-inner"></ul>'), [])


class TestDetail(unittest.TestCase):
    def test_permanent_lp_has_no_period(self):
        self.assertEqual(t.parse_period_from_detail(KIDS, TODAY), (None, None))

    def test_period_label(self):
        html = '<div id="container"><p>【期間】2026年12月1日(火)～12月25日(金)</p></div>'
        self.assertEqual(t.parse_period_from_detail(html, TODAY), (d("2026-12-01"), d("2026-12-25")))


class TestCrawl(unittest.TestCase):
    def test_only_kids50_recorded_with_null_dates(self):
        calls = []
        r = t.crawl(getter(calls), TODAY, {})
        self.assertTrue(r.complete)
        self.assertEqual(len(r.campaigns), 1)
        c = r.campaigns[0]
        self.assertEqual((c["id"], c["category"], c["start_date"], c["end_date"], c["benefit"], c["conditions_note"]),
                         ("kids50", "クーポン", None, None, "50円", "アプリ会員限定"))
        self.assertEqual(c["official_url"], "https://www.dennys.jp/campaign/kids50/")
        self.assertEqual(len(r.excluded), 4)  # 冬ギフト・ウェルネス・完全メシ・店舗限定メニュー
        self.assertEqual(calls, [t.LIST_URL, "https://www.dennys.jp/campaign/kids50/"])
        self.assertFalse({"description", "sub", "image"} & set(c))

    def test_known_skips_detail(self):
        calls = []
        r = t.crawl(getter(calls), TODAY, {"kids50": {"start_date": None, "end_date": None}})
        self.assertEqual(calls, [t.LIST_URL])
        self.assertEqual(len(r.campaigns), 1)

    def test_menu_pages_excluded_even_with_dates(self):
        html = LIST.replace("ウェルネス</h2>", "ウェルネス 12月新メニュー</h2>")
        r = t.crawl(lambda u: html if u == t.LIST_URL else KIDS, TODAY, {})
        self.assertEqual([c["id"] for c in r.campaigns], ["kids50"])

    def test_dated_coupon_lp_gets_period(self):
        html = LIST.replace("おこさまメニュー50円</h2>", "冬の半額クーポン</h2>")
        lp = '<div id="container"><p>実施期間：2026年12月10日(木)～12月20日(日)</p></div>'
        r = t.crawl(lambda u: html if u == t.LIST_URL else lp, TODAY, {})
        c = r.campaigns[0]
        self.assertEqual((c["start_date"], c["end_date"]), ("2026-12-10", "2026-12-20"))


class TestThroughEngine(unittest.TestCase):
    def test_permanent_item_ends_after_two_distinct_misses(self):
        with TempStore() as s:
            crawl.run_chain(s, t, getter([]), TODAY, {}, {})
            self.assertEqual(s.load("dennys", "kids50")["status"], "active")
            gone = LIST.replace("kids50", "kids50x").replace("おこさまメニュー50円", "おこさまメニュー")
            def g(url):
                return gone
            crawl.run_chain(s, t, g, d("2026-12-10"), {}, {})
            crawl.run_chain(s, t, g, d("2026-12-11"), {}, {})
            self.assertEqual(s.load("dennys", "kids50")["status"], "ended")


if __name__ == "__main__":
    unittest.main()
