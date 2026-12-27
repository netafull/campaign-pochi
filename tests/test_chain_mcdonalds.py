"""マクドナルドのテスト(fixture は 2026-12-27 に取得。sitemap は /campaign/・/shop/・/family/ の項目だけの写し。ネットワーク不使用)。"""
import datetime
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import mcdonalds as M
from fetch import NotFoundError

TODAY = d("2026-12-27")
B = M.BASE


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def getter_from_fixtures(calls, missing=()):
    def g(url):
        calls.append(url)
        if url in missing:
            raise NotFoundError(url)
        return read(M.FIXTURE_MAP[url])
    return g


class TestList(unittest.TestCase):
    def test_sections(self):
        items = M.parse_list(read("mcdonalds-campaign.html"))
        by = {}
        for e in items:
            by.setdefault(e["section"], []).append(e)
        self.assertEqual({k: len(v) for k, v in by.items()},
                         {"キャンペーン": 3, "商品": 12, "ファミリーサービス": 5, "インフォメーション": 4})
        info = by["インフォメーション"]
        self.assertTrue(info[0]["title"].startswith("今ならPayPayで"))
        self.assertFalse(info[0]["url"].startswith(B))  # 他社(PayPay)へのリンク
        self.assertEqual(info[1]["url"], B + "/shop/rewards/goldenlive/")
        self.assertEqual(by["キャンペーン"][2]["url"], B + "/campaign/winter-nuggets/")

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            M.parse_list("<html><body>メンテナンス中</body></html>")
        empty = "<h2>キャンペーン</h2><div id='campaign-information' data-container-fullwidth='true'></div>"
        self.assertEqual(M.parse_list(empty), [])


class TestSitemap(unittest.TestCase):
    def test_kinds(self):
        rows = M.parse_sitemap(read("mcdonalds-sitemap.xml"))
        kinds = {}
        for r in rows:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        self.assertEqual(kinds, {"cmp": 277, "hs": 91, "rewards": 25, "special": 8})
        by = {r["url"]: r for r in rows}
        self.assertEqual(by[B + "/campaign/lb-2027-fgvi2/"]["lastmod"], d("2026-12-16"))
        self.assertEqual(by[B + "/family/happyset/mymelody-kuromi-cmp01/"]["key"], "mymelody-kuromi-cmp01")
        self.assertEqual(by[B + "/family/happyset/book/story-book-contest/cmp-02/"]["key"],
                         "book-story-book-contest-cmp-02")
        self.assertNotIn(B + "/shop/rewards/faq/", by)  # FAQ・規約は拾わない
        self.assertNotIn(B + "/campaign/lb-2027-fgvi2-kiyaku/", by)
        self.assertFalse(any("/en/" in u for u in by))

    def test_structure_change(self):
        with self.assertRaises(ValueError):
            M.parse_sitemap("<html>error</html>")
        with self.assertRaises(ValueError):  # 極端に少ないのは取得の異常
            M.parse_sitemap("<urlset><url><loc>https://www.mcdonalds.co.jp/campaign/a/cmp01/</loc></url></urlset>")


class TestDetail(unittest.TestCase):
    def det(self, name):
        return M.parse_detail(read(f"mcdonalds-{name}.html"), TODAY)

    def test_x_reply_one_day(self):
        x = self.det("gracoro-cmp06")
        self.assertEqual(x["title"], "リプライで当たる！「第2弾オニオングラタン風グラコロ発売」キャンペーン")
        self.assertEqual((x["start"], x["end"]), (d("2026-12-16"), d("2026-12-16")))

    def test_x_reply_several_days_span(self):
        # 12/3・12/13・12/23 の3回 → 一番早い開始日〜一番遅い終了日
        x = self.det("beef-stew-pie-cmp03")
        self.assertEqual((x["start"], x["end"]), (d("2026-12-03"), d("2026-12-23")))

    def test_rewards_campaign_period_without_announcement(self):
        # 【キャンペーン期間】だけを読み、【当選発表期間】(12/17〜12/30)は含めない
        x = self.det("rw-ayumug")
        self.assertEqual((x["start"], x["end"]), (d("2026-10-30"), d("2026-12-03")))

    def test_lucky_bag_alt_periods(self):
        # 応募受付 11/24〜12/9 と 販売 1/1〜1/9 (1/1(金)8:00 の曜日と時刻がくっつく書き方)。結果発表期間は含めない
        x = self.det("lb-2027")
        self.assertEqual(x["title"], "マクドナルドの福袋®2027")
        self.assertEqual((x["start"], x["end"]), (d("2026-11-24"), d("2027-01-09")))
        self.assertEqual(x["apply"], (d("2026-11-24"), d("2026-12-09")))

    def test_weekday_time_workaround(self):
        self.assertEqual(M._span(["1/1(金)8:00～1/9(土)各店営業終了まで"], TODAY), (d("2027-01-01"), d("2027-01-09")))

    def test_no_labeled_period(self):
        self.assertEqual((self.det("rw-goldenlive")["start"], self.det("rw-goldenlive")["end"]), (None, None))
        stub = self.det("hs-book-story-book-contest-cmp02")  # 新しいURLへの切り替えページ
        self.assertEqual((stub["start"], stub["end"]), (None, None))

    def test_no_title(self):
        with self.assertRaises(ValueError):
            M.parse_detail("<html><body></body></html>", TODAY)


class TestGate(unittest.TestCase):
    def test_gate(self):
        self.assertEqual(M.gate("マクドナルドの福袋®2027")[::2], (True, "福袋"))
        self.assertEqual(M.gate("リプライで当たる！「第2弾オニオングラタン風グラコロ発売」キャンペーン")[::2], (True, "抽選・プレゼント"))
        self.assertFalse(M.gate("マクドナルド×鬼滅の刃 鬼滅の刃クルーセット")[0])  # コラボグッズの事前抽選販売
        self.assertFalse(M.gate("今ならPayPayでおトクなキャンペーン実施中！12/29(火)まで！")[0])
        self.assertFalse(M.gate("浜崎あゆみコラボ実施中！限定コラボグッズ続々登場！")[0])


class TestCrawl(unittest.TestCase):
    def test_first_day(self):
        calls = []
        r = M.crawl(getter_from_fixtures(calls), TODAY, {})
        self.assertFalse(r.complete)  # 導入初日は候補が上限を超えるので翌日に回す
        self.assertEqual(len(calls), 2 + M.MAX_DETAILS)
        self.assertEqual(calls[:2], [M.LIST_URL, M.SITEMAP_URL])
        self.assertLessEqual(len(calls) + 1, M.CHAIN["max_requests_per_run"])  # robots.txt を含めて上限内
        # 一覧の商品ページ・他社リンク・当選者ページは取らない
        self.assertFalse(any("/shop/rewards/win" in u or u.endswith("/campaign/winter-nuggets/") for u in calls))
        ids = {c["id"] for c in r.campaigns}
        self.assertIn("cmp-kimetsunoyaiba-cmp02-202701", ids)  # 更新日の新しい順に取る(これから始まるものが先)
        self.assertIn("rewards-ngtpouch-202612", ids)
        ng = next(c for c in r.campaigns if c["id"] == "rewards-ngtpouch-202612")
        self.assertEqual((ng["category"], ng["benefit"], ng["conditions_note"]),
                         ("抽選・プレゼント", "500名様に当たる", "Myマクドナルド リワードのポイントで応募"))
        reasons = [x["reason"] for x in r.excluded]
        self.assertEqual(sum("欄(商品" in x for x in reasons), 20)  # キャンペーン3+商品12+ファミリー5
        self.assertEqual(sum("他社サイト" in x for x in reasons), 1)
        self.assertEqual(sum("当選者向け" in x for x in reasons), 6)
        self.assertTrue(any("取得上限" in x for x in reasons))
        for c in r.campaigns:
            self.assertFalse({"description", "image"} & set(c))

    def test_known_are_not_refetched(self):
        calls = []
        r1 = M.crawl(getter_from_fixtures(calls), TODAY, {})
        known = {c["id"]: dict(c, first_seen="2026-12-27") for c in r1.campaigns}
        calls.clear()
        r2 = M.crawl(getter_from_fixtures(calls), TODAY, known)
        fetched = set(calls[2:])
        self.assertFalse(fetched & {c["official_url"] for c in r1.campaigns})
        self.assertTrue({c["id"] for c in r1.campaigns} <= {c["id"] for c in r2.campaigns})

    def test_refetch_when_sitemap_updated_after_recording(self):
        # 記録した後に sitemap の更新日が新しくなった(昨日以降)URLは取り直す(同じURLの使い回し・期間延長)
        url = B + "/campaign/kimetsunoyaiba/cmp01/"   # sitemap の更新日は 2026-12-25
        old = {"id": "cmp-kimetsunoyaiba-cmp01-202611", "title": "前回の施策", "category": "抽選・プレゼント",
               "start_date": "2026-11-01", "end_date": "2026-11-02", "official_url": url, "first_seen": "2026-11-01"}
        calls = []
        r = M.crawl(getter_from_fixtures(calls), d("2026-12-26"), {old["id"]: old})
        self.assertIn(url, calls)
        self.assertIn("cmp-kimetsunoyaiba-cmp01-202612", {c["id"] for c in r.campaigns})
        # 更新日が記録より前なら取り直さない
        calls.clear()
        same = dict(old, first_seen="2026-12-25")
        M.crawl(getter_from_fixtures(calls), d("2026-12-26"), {old["id"]: same})
        self.assertNotIn(url, calls)

    def test_after_backfill_only_recent_pages(self):
        # 一番古い記録が30日以上前なら、更新日が7日以内のページだけ詳細を取る
        known = {"x": {"id": "x", "title": "古い記録", "official_url": B + "/campaign/old/cmp01/",
                       "first_seen": "2026-11-01"}}
        calls = []
        r = M.crawl(getter_from_fixtures(calls), TODAY, known)
        lm = {s["url"]: s["lastmod"] for s in M.parse_sitemap(read("mcdonalds-sitemap.xml"))}
        for u in calls[2:]:
            self.assertLessEqual((TODAY - lm[u]).days, M.RECENT_DAYS, u)
        self.assertTrue(r.complete)

    def test_detail_404_is_excluded(self):
        calls = []
        missing = {B + "/shop/rewards/goldenlive/"}
        r = M.crawl(getter_from_fixtures(calls, missing), TODAY, {})
        self.assertIn("詳細ページが無い(404)", [x["reason"] for x in r.excluded])


class TestEngine(unittest.TestCase):
    def test_three_days_record_and_end(self):
        with TempStore() as store:
            stats_by_day = {}
            for day in ("2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30"):
                pending, stats = {}, {}
                calls = []
                crawl.run_chain(store, M, getter_from_fixtures(calls), d(day), pending, stats)
                stats_by_day[day] = (stats["mcdonalds"], len(calls))
            self.assertFalse(stats_by_day["2026-12-27"][0]["list_ok"])
            self.assertTrue(stats_by_day["2026-12-29"][0]["list_ok"])
            self.assertTrue(stats_by_day["2026-12-30"][0]["list_ok"])
            for _, n in stats_by_day.values():
                self.assertLessEqual(n + 1, M.CHAIN["max_requests_per_run"])
            recs = store.load_chain("mcdonalds")
            self.assertEqual(len(recs), 19)
            st = {r["id"]: r["status"] for r in recs}
            self.assertEqual(st["special-lb-2027-fgvi2-202611"], "active")
            lb = store.load("mcdonalds", "special-lb-2027-fgvi2-202611")
            self.assertEqual((lb["category"], lb["start_date"], lb["end_date"], lb["conditions_note"], lb["first_seen"]),
                             ("福袋", "2026-11-24", "2027-01-09", "事前抽選販売(応募受付 11/24〜12/9)", "2026-12-28"))
            self.assertEqual(st["cmp-gracoro-cmp06-202612"], "ended")   # 記録前に終わっていた(12/16)
            self.assertEqual(st["cmp-shakashaka-potato-cmp02-202612"], "ended")  # 12/28 で終了日判定
            self.assertEqual(sum(v == "active" for v in st.values()), 7)
            # 4日目は記録済みを取り直さない(除外のページだけ。導入30日の間は残る)
            self.assertLessEqual(stats_by_day["2026-12-30"][1], 2 + 3)


if __name__ == "__main__":
    unittest.main()
