"""ローソンのテスト(fixture は 2026-12-27 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import lawson as L

TODAY = d("2026-12-27")


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def getter_from_fixtures(calls):
    def g(url):
        calls.append(url)
        return read(L.FIXTURE_MAP[url])
    return g


class TestLists(unittest.TestCase):
    def test_sale_list(self):
        es = L.parse_sale_list(read("lawson-sale.html"), TODAY)
        self.assertEqual(len(es), 60)  # コメント内のダミー項目は数えない
        e = next(x for x in es if x["id"] == "sale-1535651")
        self.assertEqual((e["title"], e["start"], e["end"]), ("アイス値引券がもらえるキャンペーン", d("2026-12-22"), d("2027-01-11")))
        self.assertTrue(all(x["start"] and x["end"] for x in es))

    def test_app_list_only_pickup_and_news(self):
        es = L.parse_app_list(read("lawson-lab-app.html"))
        self.assertEqual([x["id"] for x in es],
                         ["app-1535226", "app-1535094", "app-1535325", "app-1534209", "app-1534199", "app-1534060"])
        self.assertNotIn("特徴・使い方はこちら", [x["title"] for x in es])  # 機能紹介は含めない

    def test_entame_list(self):
        es = L.parse_entame_list(read("lawson-campaign.html"))
        self.assertEqual(len(es), 9)
        self.assertIn("lgacha", [x["slug"] for x in es])
        self.assertTrue(all(x["url"].startswith(L.BASE + "/lab/campaign/") for x in es))

    def test_structure_change_and_zero(self):
        for f in (lambda h: L.parse_sale_list(h, TODAY), L.parse_app_list, L.parse_entame_list):
            with self.assertRaises(ValueError):
                f("<html><body>メンテナンス中</body></html>")
        self.assertEqual(L.parse_sale_list('<article id="recommendSaleList"></article>', TODAY), [])


class TestDetail(unittest.TestCase):
    def test_app_period_span(self):
        # エントリー・購入期間 12/8〜1/11、応募期間〜1/14、クーポン利用期間〜1/18 → 一番早い開始〜一番遅い終了
        self.assertEqual(L.parse_app_period(read("lawson-app-1534199.html"), TODAY), (d("2026-12-08"), d("2027-01-18")))
        self.assertEqual(L.parse_app_period(read("lawson-app-1535094.html"), TODAY), (d("2026-12-22"), d("2026-12-28")))
        self.assertEqual(L.parse_app_period(read("lawson-app-1535226.html"), TODAY), (d("2026-12-29"), d("2027-01-18")))
        self.assertEqual(L.parse_app_period(read("lawson-app-1534060.html"), TODAY), (d("2026-12-01"), d("2027-01-11")))

    def test_app_period_missing(self):
        self.assertEqual(L.parse_app_period('<article id="article">説明だけ</article>', TODAY), (None, None))

    def test_lab_period_reads_alt_and_skips_reward_ticket_period(self):
        # 購入期間 12/1〜12/31・応募期間〜1/7。景品の発券期間(1/19〜1/31)は読まない
        self.assertEqual(L.parse_lab_period(read("lawson-lab-lgacha.html"), TODAY), (d("2026-12-01"), d("2027-01-07")))


class TestGate(unittest.TestCase):
    def test_rotation_excluded(self):
        for t in ("お菓子1個もらえるキャンペーン", "チルド飲料またはデザート1個もらえるキャンペーン",
                  "対象のカップ麺を2個同時購入で100円引", "対象のチキンを2個一緒に買うごとに50円引", "ワイン お買い得セール"):
            ok, why, _ = L.gate(t, "sale")
            self.assertFalse(ok, t)
            self.assertIn("週替わり", why)

    def test_categories(self):
        self.assertEqual(L.category_of("アイス値引券がもらえるキャンペーン"), "クーポン")
        self.assertEqual(L.category_of("ローソンアプリに新規でポイントカードを連携すると、無料券がもらえる！"), "クーポン")
        self.assertEqual(L.category_of("ハーゲンダッツ200円引クーポンが抽選でもらえるキャンペーン！"), "抽選・プレゼント")

    def test_payment_excluded(self):
        self.assertFalse(L.gate("「驚愕ギフトカード祭」キャンぺーン｜対象ギフトカード購入で最大80,000ポイントが当たるチャンス！", "app")[0])


class TestCrawl(unittest.TestCase):
    def test_recorded_and_excluded(self):
        calls = []
        r = L.crawl(getter_from_fixtures(calls), TODAY, {})
        self.assertTrue(r.complete)
        by = {c["id"]: c for c in r.campaigns}
        self.assertEqual(sorted(by), sorted([
            "sale-1535651", "sale-1535456", "sale-1535288",
            "app-1535226", "app-1535094", "app-1534199", "app-1534060", "lab-lgacha-202612"]))
        self.assertEqual((by["lab-lgacha-202612"]["start_date"], by["lab-lgacha-202612"]["end_date"]),
                         ("2026-12-01", "2027-01-07"))
        self.assertEqual(by["sale-1535456"]["category"], "クーポン")
        self.assertEqual(by["sale-1535456"]["source_url"], L.SALE_URL)
        self.assertEqual(len(r.excluded), 67)
        self.assertEqual(sum("週替わり" in x["reason"] for x in r.excluded), 57)
        # 一覧3 + アプリ詳細4 + 特設1(除外した項目の詳細は取らない)
        self.assertEqual(len(calls), 8)
        for c in r.campaigns:
            self.assertFalse({"description", "image"} & set(c))

    def test_known_app_items_skip_detail_but_lab_is_refetched(self):
        first = L.crawl(getter_from_fixtures([]), TODAY, {})
        known = {c["id"]: c for c in first.campaigns}
        calls = []
        r = L.crawl(getter_from_fixtures(calls), TODAY, known)
        self.assertEqual(calls, [L.SALE_URL, L.APP_URL, L.ENTAME_URL, L.BASE + "/lab/campaign/lgacha/"])
        self.assertEqual({c["id"]: c["end_date"] for c in r.campaigns}, {c["id"]: c["end_date"] for c in first.campaigns})

    def test_unreadable_app_detail_is_incomplete(self):
        def g(url):
            if url in (L.SALE_URL, L.APP_URL, L.ENTAME_URL) or url.endswith("/lgacha/"):
                return read(L.FIXTURE_MAP[url])
            return '<article id="article">期間の欄が無い</article>'
        r = L.crawl(g, TODAY, {})
        self.assertFalse(r.complete)
        self.assertFalse(any(c["id"].startswith("app-") for c in r.campaigns))

    def test_detail_cap(self):
        orig = L.MAX_DETAILS
        try:
            L.MAX_DETAILS = 2
            calls = []
            r = L.crawl(getter_from_fixtures(calls), TODAY, {})
            self.assertFalse(r.complete)
            self.assertEqual(len(calls), 3 + 2)
        finally:
            L.MAX_DETAILS = orig

    def test_request_budget(self):
        # robots.txt 1 + 一覧3 + 詳細の上限 が CHAIN の上限に収まる(上限超えでチェーン全体が止まらないように)
        self.assertLessEqual(1 + 3 + L.MAX_DETAILS, L.CHAIN["max_requests_per_run"])
        self.assertGreaterEqual(L.CHAIN["request_interval_seconds"], 8)


class TestThroughEngine(unittest.TestCase):
    def test_record_and_end_by_date(self):
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, L, getter_from_fixtures([]), TODAY, {}, stats)
            self.assertEqual(stats["lawson"]["new_campaigns"], 8)
            crawl.run_chain(s, L, getter_from_fixtures([]), d("2026-12-29"), {}, {})
            self.assertEqual(s.load("lawson", "app-1535094")["status"], "ended")   # 12/28まで
            self.assertEqual(s.load("lawson", "sale-1535651")["status"], "active")  # 1/11まで

    def test_offline_getter(self):
        g = crawl.OfflineGetter(FIXTURES, [L]).for_chain(L.CHAIN)
        self.assertEqual(g(L.SALE_URL), read("lawson-sale.html"))


if __name__ == "__main__":
    unittest.main()
