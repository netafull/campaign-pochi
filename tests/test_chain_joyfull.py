"""ジョイフルのテスト(fixture は 2026-12-09 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import joyfull as t

LIST = (FIXTURES / "joyfull-news-campaign.html").read_text(encoding="utf-8")
DETAIL = (FIXTURES / "joyfull-detail-114.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


class TestParseList(unittest.TestCase):
    def test_entries(self):
        es = t.parse_list(LIST)
        self.assertEqual([e["id"] for e in es], ["120", "114"])
        self.assertEqual(es[0]["posted"], d("2026-11-24"))
        self.assertEqual(es[0]["url"], "https://www.joyfull.co.jp/news/120")

    def test_other_categories_are_ignored(self):
        html = LIST.replace('data-cat="campaign"', 'data-cat="shop"', 1)
        self.assertEqual([e["id"] for e in t.parse_list(html)], ["114"])

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            t.parse_list("<html><body>メンテナンス中</body></html>")
        self.assertEqual(t.parse_list('<div class="menu-grid"></div> news-title'), [])

    def test_detail_without_period(self):
        self.assertEqual(t.parse_period_from_detail(DETAIL, TODAY)[1], None)  # ハイキュー: 終了日の記載なし


class TestCrawl(unittest.TestCase):
    def test_stamp_rally_recorded_collab_excluded(self):
        calls = []
        def g(url):
            calls.append(url)
            return LIST
        r = t.crawl(g, TODAY, {})
        self.assertTrue(r.complete)
        self.assertEqual(calls, [t.LIST_URL])   # 期間がタイトルにあるので詳細は取らない
        self.assertEqual(len(r.campaigns), 1)
        c = r.campaigns[0]
        self.assertEqual((c["id"], c["category"], c["start_date"], c["end_date"], c["conditions_note"]),
                         ("120", "ポイント", "2026-11-24", "2027-03-30", "公式アプリ"))
        self.assertEqual(c["title"], "【ジョイフル公式アプリ】スタンプラリーキャンペーン開催！")  # 末尾の「／期間」は外す
        self.assertEqual(len(r.excluded), 1)
        self.assertIn("コラボ", r.excluded[0]["reason"])

    def test_title_without_period_fetches_detail_once(self):
        html = LIST.replace("／2026年11月24日（火）15時～2027年3月30日（火）14時59分", "")
        lp = '<h3 class="news-title">x</h3><p>【実施期間】2026年12月1日(火)～12月20日(日)</p> 一覧に戻る'
        calls = []
        def g(url):
            calls.append(url)
            return html if url == t.LIST_URL else lp
        r = t.crawl(g, TODAY, {})
        self.assertEqual((r.campaigns[0]["start_date"], r.campaigns[0]["end_date"]), ("2026-12-01", "2026-12-20"))
        self.assertEqual(calls, [t.LIST_URL, "https://www.joyfull.co.jp/news/120"])
        calls.clear()
        known = {"120": r.campaigns[0]}
        r2 = t.crawl(g, TODAY, known)
        self.assertEqual(calls, [t.LIST_URL])
        self.assertEqual(r2.campaigns[0]["end_date"], "2026-12-20")

    def test_unreadable_is_incomplete(self):
        html = LIST.replace("／2026年11月24日（火）15時～2027年3月30日（火）14時59分", "")
        r = t.crawl(lambda u: html if u == t.LIST_URL else "<p>説明のみ</p>", TODAY, {})
        self.assertFalse(r.complete)
        self.assertEqual(len(r.campaigns), 1)


class TestThroughEngine(unittest.TestCase):
    def test_record_and_end(self):
        with TempStore() as s:
            crawl.run_chain(s, t, lambda u: LIST, TODAY, {}, {})
            self.assertEqual(s.load("joyfull", "120")["status"], "active")
            crawl.run_chain(s, t, lambda u: LIST, d("2027-03-31"), {}, {})
            self.assertEqual(s.load("joyfull", "120")["status"], "ended")

    def test_offline_getter(self):
        g = crawl.OfflineGetter(FIXTURES, [t]).for_chain(t.CHAIN)
        self.assertEqual(g(t.LIST_URL), LIST)


if __name__ == "__main__":
    unittest.main()
