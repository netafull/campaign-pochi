"""ココスのテスト(fixture は 2026-12-09 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import cocos as t

LIST = (FIXTURES / "cocos-campaign-2026.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def getter(calls, over=None):
    def g(url):
        calls.append(url)
        return t.FIXTURE_MAP and read(t.FIXTURE_MAP[url]) if url in t.FIXTURE_MAP else read("cocos-detail-halloween.html")
    return g


class TestParseList(unittest.TestCase):
    def test_entries_and_status(self):
        es = t.parse_list(LIST)
        self.assertEqual(len(es), 10)  # 1ページ目の10件(ページ送りのリンクは含まない)
        by = {e["id"]: e for e in es}
        self.assertEqual(by["2026-1124-123988"]["status"], "ended")
        self.assertEqual(by["2026-1112-123000"]["status"], "notice")
        self.assertEqual(by["2026-1112-122028"]["status"], "normal")
        self.assertTrue(by["2026-1112-122028"]["title"].startswith("『包み焼きハンバーグ』"))  # 【11月24日(火)開始】は外す
        self.assertTrue(by["2026-1104-120115"]["title"].startswith("～ココスのクリスマス2026～"))
        self.assertEqual(by["2026-1201-124648"]["posted"], d("2026-12-01"))

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            t.parse_list("<html><body>メンテナンス中</body></html>")
        self.assertEqual(t.parse_list('<ul class="newslist" data-x="/news/"></ul>'), [])


class TestDetail(unittest.TestCase):
    def test_teikei_period_and_condition(self):
        r = t.parse_detail(read("cocos-detail-couponfes.html"), TODAY)
        self.assertEqual((r["start"], r["end"], r["conditions"]), (d("2026-11-24"), d("2026-11-30"), "ココウェブ会員様"))

    def test_other_formats(self):
        self.assertEqual(t.parse_detail(read("cocos-detail-uber.html"), TODAY)["end"], d("2026-12-14"))   # 本文の日付範囲
        x = t.parse_detail(read("cocos-detail-xmas.html"), TODAY)
        self.assertEqual((x["start"], x["end"]), (d("2026-11-04"), d("2026-12-25")))                      # ご予約期間
        f = t.parse_detail(read("cocos-detail-fukubukuro.html"), TODAY)
        self.assertEqual((f["start"], f["end"]), (d("2026-11-20"), None))                                 # 予約開始日のみ
        h = t.parse_detail(read("cocos-detail-halloween.html"), TODAY)
        self.assertEqual((h["start"], h["end"]), (d("2026-10-27"), None))                                 # なくなり次第終了

    def test_no_period(self):
        r = t.parse_detail('<div class="base_entry">お知らせ</div>お知らせ一覧に戻る', TODAY)
        self.assertEqual((r["start"], r["end"]), (None, None))


class TestCrawl(unittest.TestCase):
    def test_recorded_and_excluded(self):
        calls = []
        r = t.crawl(getter(calls), TODAY, {})
        self.assertTrue(r.complete)
        self.assertEqual(sorted(c["id"] for c in r.campaigns),
                         ["2026-1104-120115", "2026-1112-122028", "2026-1120-123001", "2026-1201-124648"])
        by = {c["id"]: c for c in r.campaigns}
        self.assertEqual((by["2026-1201-124648"]["category"], by["2026-1201-124648"]["benefit"]), ("値引き", "30%OFF"))
        self.assertEqual((by["2026-1112-122028"]["category"], by["2026-1112-122028"]["start_date"], by["2026-1112-122028"]["end_date"]),
                         ("クーポン", "2026-11-24", "2026-11-30"))
        self.assertEqual(by["2026-1120-123001"]["category"], "福袋")
        self.assertIsNone(by["2026-1120-123001"]["end_date"])
        self.assertEqual(by["2026-1104-120115"]["end_date"], "2026-12-25")
        reasons = [x["reason"] for x in r.excluded]
        self.assertEqual(len(r.excluded), 6)
        self.assertEqual(sum("終了" in x for x in reasons), 3)   # 【終了しました】2件+同タイトルの終了済み1件
        self.assertEqual(sum("予告" in x for x in reasons), 1)
        self.assertEqual(sum("施策の語が無い" in x for x in reasons), 2)  # コラボマグネット・プロジェクトセカイ
        self.assertEqual(calls[0], "https://www.cocos-jpn.co.jp/news/2026/campaign/")
        self.assertEqual(len(calls), 5)  # 一覧1+詳細4

    def test_known_skips_detail(self):
        first = t.crawl(getter([]), TODAY, {})
        known = {c["id"]: c for c in first.campaigns}
        calls = []
        r = t.crawl(getter(calls), TODAY, known)
        self.assertEqual(calls, [t.list_url(2026)])
        self.assertEqual(len(r.campaigns), 4)

    def test_january_also_reads_previous_year(self):
        calls = []
        def g(url):
            calls.append(url)
            return '<ul><li><a href="/news/2027/campaign/x.html"></a></li></ul> postdate' if "2027" in url else LIST
        r = t.crawl(g, d("2027-01-05"), {})
        self.assertEqual(calls[:2], [t.list_url(2027), t.list_url(2026)])  # 年の替わり目は前年の1ページ目も見る
        # 3月以降は今年だけ
        calls.clear()
        t.crawl(lambda u: (calls.append(u), "<ul></ul> postdate")[1], d("2027-03-01"), {})
        self.assertEqual(calls, [t.list_url(2027)])

    def test_old_unrecorded_posts_skip_detail(self):
        calls = []
        old = t.MAX_AGE_DAYS
        try:
            t.MAX_AGE_DAYS = 60
            r = t.crawl(getter(calls), d("2027-02-28"), {})
        finally:
            t.MAX_AGE_DAYS = old
        self.assertEqual(r.campaigns, [])
        self.assertTrue(any("60日" in x["reason"] for x in r.excluded))
        self.assertFalse(any("/news/2026/campaign/1" in u for u in calls))

    def test_unreadable_period_is_incomplete(self):
        def g(url):
            return LIST if url == t.list_url(2026) else '<div class="base_entry">説明のみ</div>お知らせ一覧に戻る'
        r = t.crawl(g, TODAY, {})
        self.assertFalse(r.complete)
        self.assertEqual(len(r.campaigns), 4)


class TestThroughEngine(unittest.TestCase):
    def test_record_and_end(self):
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, t, getter([]), TODAY, {}, stats)
            self.assertEqual(stats["cocos"]["new_campaigns"], 4)
            crawl.run_chain(s, t, getter([]), d("2026-12-15"), {}, {})
            self.assertEqual(s.load("cocos", "2026-1201-124648")["status"], "ended")
            self.assertEqual(s.load("cocos", "2026-1104-120115")["status"], "active")  # 12/25まで

    def test_offline_getter(self):
        g = crawl.OfflineGetter(FIXTURES, [t]).for_chain(t.CHAIN)
        self.assertEqual(g(t.list_url(2026)), LIST)


class TestYearStartListMissing(unittest.TestCase):
    """年初に今年の一覧が404でも前年分で続行し、それ以外の404は例外のまま。"""

    def _getter(self, missing):
        def g(url):
            if url in missing:
                raise t.NotFoundError(url)
            if url in (t.list_url(2026), t.list_url(2027)):
                return LIST
            return read("cocos-detail-halloween.html")
        return g

    def test_january_this_year_404_continues_with_previous_year(self):
        r = t.crawl(self._getter({t.list_url(2027)}), d("2027-01-05"), {})
        self.assertGreater(len(r.campaigns) + len(r.excluded), 0)  # 前年分が処理された
        self.assertFalse(r.complete)  # 404の理由が区別できないので終了判定はしない
        self.assertIn("404", r.note)

    def test_previous_year_404_still_raises(self):
        with self.assertRaises(t.NotFoundError):
            t.crawl(self._getter({t.list_url(2026)}), d("2027-01-05"), {})

    def test_both_404_raises(self):
        with self.assertRaises(t.NotFoundError):
            t.crawl(self._getter({t.list_url(2026), t.list_url(2027)}), d("2027-01-05"), {})

    def test_non_year_start_this_year_404_still_raises(self):
        with self.assertRaises(t.NotFoundError):
            t.crawl(self._getter({t.list_url(2026)}), d("2026-12-09"), {})

    def test_february_is_also_year_start(self):
        r = t.crawl(self._getter({t.list_url(2027)}), d("2027-02-10"), {})
        self.assertFalse(r.complete)

    def test_march_this_year_404_still_raises(self):
        with self.assertRaises(t.NotFoundError):
            t.crawl(self._getter({t.list_url(2027)}), d("2027-03-01"), {})

    def test_normal_run_has_no_note(self):
        r = t.crawl(self._getter(set()), TODAY, {})
        self.assertEqual(r.note, "")


if __name__ == "__main__":
    unittest.main()
