"""吉野家パーサのテスト(fixture は 2026-12-09 に取得した一覧ページ1枚。ネットワーク不使用)。"""
import json
import unittest

import helpers
from helpers import FIXTURES, TempStore, d
import crawl
from chains import yoshinoya as y

HTML = (FIXTURES / "yoshinoya-campaign.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


class TestParseList(unittest.TestCase):
    def test_counts_and_dedupe(self):
        entries = y.parse_list(HTML, TODAY)
        self.assertEqual(len(entries), 8)  # 店舗4+公式通販3+その他1(「注目のキャンペーン」の再掲は除く)
        self.assertEqual(len({e["url"] for e in entries}), 8)

    def test_periods(self):
        by = {e["url"].rstrip("/").split("/")[-1]: e for e in y.parse_list(HTML, TODAY)}
        e = by["nenmatsu-kanshasai_202612"]
        self.assertEqual((e["start"], e["end"]), (d("2026-12-01"), d("2026-12-28")))
        e = by["yoshinoyapreca_202611"]
        self.assertEqual((e["start"], e["end"]), (d("2026-11-26"), d("2027-02-26")))
        self.assertNotIn("NEW", e["period_text"])

    def test_undated_entries_have_no_dates(self):
        undated = [e for e in y.parse_list(HTML, TODAY) if e["start"] is None and e["end"] is None]
        self.assertEqual(len(undated), 3)  # 【常時販売】など

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            y.parse_list("<html><body><h1>メンテナンス中</h1></body></html>", TODAY)

    def test_zero_items_is_empty_list(self):
        self.assertEqual(y.parse_list('<main><div class="campaign__wrapper"></div></main>', TODAY), [])


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.campaigns, self.excluded = y.build(y.parse_list(HTML, TODAY))

    def test_recorded_and_excluded_counts(self):
        self.assertEqual(len(self.campaigns), 5)
        self.assertEqual(len(self.excluded), 3)
        self.assertTrue(all("期間" in x["reason"] for x in self.excluded))

    def test_fields(self):
        by = {c["id"]: c for c in self.campaigns}
        c = by["nenmatsu-kanshasai_202612"]
        self.assertEqual((c["category"], c["start_date"], c["end_date"], c["conditions_note"]),
                         ("クーポン", "2026-12-01", "2026-12-28", "公式アプリ限定"))
        self.assertEqual(c["official_url"], "https://www.yoshinoya.com/campaign/nenmatsu-kanshasai_202612/")
        self.assertEqual(c["source_url"], "https://www.yoshinoya.com/campaign/")
        c = by["yoshinoyapreca_202611"]
        self.assertEqual((c["category"], c["benefit"]), ("ポイント", "2%から10%に増額"))
        cats = sorted(c["category"] for c in self.campaigns)
        self.assertEqual(cats, ["クーポン", "クーポン", "ポイント", "ポイント", "抽選・プレゼント"])

    def test_external_ids_are_stable(self):
        ids = {c["id"] for c in self.campaigns if c["id"].startswith("ext-")}
        again = {c["id"] for c in y.build(y.parse_list(HTML, TODAY))[0] if c["id"].startswith("ext-")}
        self.assertEqual(ids, again)
        self.assertEqual(len(ids), 3)

    def test_no_description_or_image_in_records(self):
        for c in self.campaigns:
            self.assertFalse({"description", "image", "img"} & set(c))

    def test_product_only_entry_is_excluded(self):
        # 期間はあるが施策の語が無い(新商品・フェアの紹介)ものは記録しない
        html = HTML.replace("楽天ペイアプリで早速ゲット！吉野家で使えるおトクなクーポン配信中", "新登場！牛すき鍋膳 12月10日発売")
        campaigns, excluded = y.build(y.parse_list(html, TODAY))
        self.assertEqual(len(campaigns), 4)
        self.assertTrue(any("施策の語が無い" in x["reason"] for x in excluded))

    def test_discount_entry_is_recorded(self):
        html = HTML.replace("楽天ペイアプリで早速ゲット！吉野家で使えるおトクなクーポン配信中", "牛すき祭 税込100円引き")
        c = {c["title"]: c for c in y.build(y.parse_list(html, TODAY))[0]}["牛すき祭 税込100円引き"]
        self.assertEqual((c["category"], c["benefit"]), ("値引き", "100円引き"))


class TestCrawlThroughEngine(unittest.TestCase):
    def test_crawl_uses_one_request_and_records(self):
        calls = []

        def getter(url):
            calls.append(url)
            return HTML
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, y, getter, TODAY, {}, stats)
            self.assertEqual(calls, ["https://www.yoshinoya.com/campaign/"])
            self.assertEqual(stats["yoshinoya"]["new_campaigns"], 5)
            self.assertEqual(stats["yoshinoya"]["excluded"], 3)
            self.assertEqual(len(s.load_chain("yoshinoya")), 5)

    def test_offline_mode_reads_fixture(self):
        g = crawl.OfflineGetter(FIXTURES, [y]).for_chain(y.CHAIN)
        self.assertEqual(g(y.LIST_URL), HTML)
        with self.assertRaises(Exception):
            g("https://www.yoshinoya.com/robots.txt")

    def test_ends_after_end_date(self):
        with TempStore() as s:
            crawl.run_chain(s, y, lambda u: HTML, TODAY, {}, {})
            crawl.run_chain(s, y, lambda u: HTML, d("2026-12-29"), {}, {})
            r = s.load("yoshinoya", "nenmatsu-kanshasai_202612")
            self.assertEqual((r["status"], r["ended_on"]), ("ended", "2026-12-28"))


if __name__ == "__main__":
    unittest.main()
