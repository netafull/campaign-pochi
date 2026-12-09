"""タリーズのテスト(fixture は 2026-12-09 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import tullys as t

LIST = (FIXTURES / "tullys-campaign.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


def getter_from_fixtures(calls):
    def g(url):
        calls.append(url)
        return (FIXTURES / t.FIXTURE_MAP[url]).read_text(encoding="utf-8")
    return g


class TestParseList(unittest.TestCase):
    def test_counts_and_ids(self):
        es = t.parse_list(LIST, TODAY)
        self.assertEqual(len(es), 5)
        self.assertEqual(es[0]["id"], "2026-12-122line-gift1-get1")
        self.assertEqual(es[0]["start"], d("2026-12-02"))
        self.assertEqual(es[0]["title"], "今だけお得！LINE ギフト限定『Gift1 Get1 キャンペーン』！")  # 先頭の【12/2（水）～】は外す
        self.assertIsNone(es[4]["start"])

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            t.parse_list("<html><body>メンテナンス中</body></html>", TODAY)
        self.assertEqual(t.parse_list('<ul class="campaignitem_list"></ul>', TODAY), [])


class TestDetail(unittest.TestCase):
    def read(self, name):
        return (FIXTURES / name).read_text(encoding="utf-8")

    def test_period_labels(self):
        self.assertEqual(t.parse_period_from_detail(self.read("tullys-detail-gift1get1.html"), TODAY),
                         (d("2026-12-02"), d("2026-12-25")))   # ■応募期間(10:59まで)
        self.assertEqual(t.parse_period_from_detail(self.read("tullys-detail-rakuten.html"), TODAY),
                         (d("2026-12-01"), d("2026-12-31")))   # ■キャンペーン期間
        self.assertEqual(t.parse_period_from_detail(self.read("tullys-detail-holiday.html"), TODAY),
                         (d("2026-11-19"), d("2026-12-25")))   # ■実施期間 注文対象期間(付与予定日は読まない)
        self.assertEqual(t.parse_period_from_detail(self.read("tullys-detail-stamp.html"), TODAY),
                         (d("2026-11-18"), d("2026-12-25")))   # 特典引換期間(12/31)は読まない

    def test_no_period_label(self):
        self.assertEqual(t.parse_period_from_detail("<main>説明だけ</main>", TODAY), (None, None))


class TestCrawl(unittest.TestCase):
    def test_recorded_and_excluded(self):
        calls = []
        r = t.crawl(getter_from_fixtures(calls), TODAY, {})
        self.assertTrue(r.complete)
        self.assertEqual(len(r.campaigns), 4)
        by = {c["id"]: c for c in r.campaigns}
        c = by["2026-11-121-2"]
        self.assertEqual((c["category"], c["start_date"], c["end_date"], c["benefit"]),
                         ("ポイント", "2026-12-01", "2026-12-31", "ポイント2倍"))
        self.assertEqual(by["2026-11-1119500offget-holiday"]["category"], "クーポン")
        self.assertEqual(by["2026-10-1118get-line"]["category"], "ポイント")
        g = by["2026-12-122line-gift1-get1"]
        self.assertEqual((g["category"], g["end_date"]), ("抽選・プレゼント", "2026-12-25"))
        self.assertEqual(len(r.excluded), 1)
        self.assertIn("開始日", r.excluded[0]["reason"])
        self.assertEqual(len(calls), 5)  # 一覧1+詳細4(除外した項目の詳細は取らない)
        for c in r.campaigns:
            self.assertFalse({"description", "image"} & set(c))

    def test_known_items_skip_detail(self):
        calls = []
        first = t.crawl(getter_from_fixtures([]), TODAY, {})
        known = {c["id"]: c for c in first.campaigns}
        r = t.crawl(getter_from_fixtures(calls), TODAY, known)
        self.assertEqual(calls, [t.LIST_URL])
        self.assertEqual([c["end_date"] for c in r.campaigns], [c["end_date"] for c in first.campaigns])

    def test_unreadable_detail_is_incomplete(self):
        def g(url):
            return LIST if url == t.LIST_URL else "<main>期間の欄が無い</main>"
        r = t.crawl(g, TODAY, {})
        self.assertFalse(r.complete)
        self.assertEqual(len(r.campaigns), 4)
        self.assertTrue(all(c["end_date"] is None and c["start_date"] for c in r.campaigns))

    def test_product_only_dated_entry_excluded(self):
        html = LIST.replace("【12/1（火）～】楽天ポイントカード ポイント2倍キャンペーン！", "【12/1（火）～】新商品フェア開催")
        r = t.crawl(lambda u: html if u == t.LIST_URL else (FIXTURES / "tullys-detail-stamp.html").read_text(encoding="utf-8"), TODAY, {})
        self.assertTrue(any("施策の語が無い" in x["reason"] for x in r.excluded))


class TestThroughEngine(unittest.TestCase):
    def test_record_and_end_by_date(self):
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, t, getter_from_fixtures([]), TODAY, {}, stats)
            self.assertEqual(stats["tullys"]["new_campaigns"], 4)
            crawl.run_chain(s, t, getter_from_fixtures([]), d("2026-12-26"), {}, {})
            self.assertEqual(s.load("tullys", "2026-10-1118get-line")["status"], "ended")
            self.assertEqual(s.load("tullys", "2026-11-121-2")["status"], "active")  # 12/31まで

    def test_offline_getter(self):
        g = crawl.OfflineGetter(FIXTURES, [t]).for_chain(t.CHAIN)
        self.assertEqual(g(t.LIST_URL), LIST)


if __name__ == "__main__":
    unittest.main()
