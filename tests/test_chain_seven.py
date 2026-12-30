"""セブン-イレブンのパーサのテスト(fixture は 2026-12-09 に取得した一覧1枚+詳細19枚。ネットワーク不使用)。"""
import contextlib
import io
import unittest

import helpers
from helpers import FIXTURES, TempStore, d
import crawl
from fetch import NotFoundError
from chains import seven as s

TODAY = d("2026-12-09")
LIST_HTML = (FIXTURES / "seven-cmp-list.html").read_text(encoding="utf-8")


def detail(slug: str) -> str:
    return (FIXTURES / f"seven-cmp-{slug}.html").read_text(encoding="utf-8")


def fixture_getter(calls=None):
    def get(url):
        if calls is not None:
            calls.append(url)
        name = s.FIXTURE_MAP.get(url)
        if not name:
            raise NotFoundError(url)
        return (FIXTURES / name).read_text(encoding="utf-8")
    return get


class TestParseList(unittest.TestCase):
    def setUp(self):
        self.entries = s.parse_list(LIST_HTML)
        self.by = {e["href"]: e for e in self.entries}

    def test_counts_by_kind(self):
        kinds = [e["kind"] for e in self.entries]
        self.assertEqual(len(self.entries), 35)
        self.assertEqual(kinds.count("cmp"), 22)
        self.assertEqual(kinds.count("internal"), 5)   # 7mp_service・v_point・フェア3件
        self.assertEqual(kinds.count("external"), 8)   # POSA枠と nanaco

    def test_navigation_is_not_picked_up(self):
        self.assertNotIn("/owner/", self.by)
        self.assertNotIn("/cmp/snscmppdf.html", self.by)

    def test_sections(self):
        self.assertEqual(self.by["/cmp/chkn2612.html"]["section"], "sale")
        self.assertEqual(self.by["/cmp/app_ktb.html"]["section"], "app")
        self.assertEqual(self.by["/cmp/sauna2611.html"]["section"], "local")
        self.assertEqual(self.by["/cmp/burrito2612.html"]["section"], "pre")

    def test_ids(self):
        self.assertEqual(self.by["/cmp/app_asahi2612.html"]["id"], "app_asahi2612")

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            s.parse_list("<html><body><h1>メンテナンス中</h1></body></html>")

    def test_zero_items_is_empty_list(self):
        self.assertEqual(s.parse_list('<ul class="link-img-list col3-01"></ul>'), [])


class TestParseDetail(unittest.TestCase):
    def p(self, slug):
        return s.parse_detail(detail(slug), TODAY)

    def test_simple_period(self):
        r = self.p("chkn2612")
        self.assertEqual((r["start"], r["end"], r["rolling"]), (d("2026-12-04"), d("2026-12-10"), False))
        self.assertEqual(r["title"], "対象のチキンを一度に2個買うと50円引き！")

    def test_title_whitespace_is_collapsed(self):
        self.assertNotIn("\t", self.p("mcc2611")["title"])
        self.assertFalse(self.p("mcc2611")["title"].endswith("セブン‐イレブン"))

    def test_time_in_period(self):
        r = self.p("kigd2612")
        self.assertEqual((r["start"], r["end"]), (d("2026-12-01"), d("2026-12-14")))

    def test_coupon_use_period_extends_end(self):
        r = self.p("krlbr2611")  # 発券 11/30-12/13、利用 11/30-12/20
        self.assertEqual((r["start"], r["end"]), (d("2026-11-30"), d("2026-12-20")))
        r = self.p("hotdrink2610")
        self.assertEqual((r["start"], r["end"]), (d("2026-10-19"), d("2027-02-21")))

    def test_year_rolls_over(self):
        r = self.p("app_asahi2612")
        self.assertEqual((r["start"], r["end"]), (d("2026-12-09"), d("2027-01-13")))

    def test_planned_period(self):
        r = self.p("burrito2612")  # 「実施予定期間」
        self.assertEqual((r["start"], r["end"]), (d("2026-12-11"), d("2026-12-17")))

    def test_first_half_second_half(self):
        r = self.p("app_lottery2612")  # 前半 12/1-12/15 / 後半 12/16-12/31 / クーポン利用 〜1/10
        self.assertEqual((r["start"], r["end"], r["rolling"]), (d("2026-12-01"), d("2027-01-10"), False))

    def test_day_list_format(self):
        r = self.p("sntt_sweets2612")  # 実施日 1週目…3週目の金土日
        self.assertEqual((r["start"], r["end"]), (d("2026-12-04"), d("2026-12-20")))

    def test_rolling_pages_have_no_end(self):
        for slug in ("app_ktb", "app_mlcp", "okwr"):
            r = self.p(slug)
            self.assertTrue(r["rolling"], slug)
            self.assertIsNone(r["end"], slug)
            self.assertIsNotNone(r["start"], slug)

    def test_no_period_gives_none(self):
        r = s.parse_detail("<html><title>テスト｜セブン‐イレブン</title><body>本文だけ</body></html>", TODAY)
        self.assertEqual((r["start"], r["end"], r["title"]), (None, None, "テスト"))

    def test_missing_title_raises(self):
        with self.assertRaises(ValueError):
            s.parse_detail("<html><body>x</body></html>", TODAY)


class TestGate(unittest.TestCase):
    def setUp(self):
        self.entries = s.parse_list(LIST_HTML)

    def test_recorded_candidates_and_exclusions(self):
        ok = [e["id"] for e in self.entries if s.gate(e)[0]]
        self.assertEqual(len(ok), 19)
        reasons = {e["id"] or e["title"]: s.gate(e)[1] for e in self.entries if not s.gate(e)[0]}
        self.assertEqual(len(reasons), 16)
        self.assertIn("プライチ", reasons["plaichi"])
        self.assertIn("決済系", reasons["paypay2611"])
        self.assertIn("施策の語が無い", reasons["ck2612"])
        self.assertEqual(sum("他社サイト" in r for r in reasons.values()), 8)
        self.assertEqual(sum("/cmp/ 配下" in r for r in reasons.values()), 5)

    def test_exclusion_examples(self):
        by = {e["id"] or e["title"]: e for e in self.entries}
        self.assertFalse(s.gate(by["plaichi"])[0])
        self.assertFalse(s.gate(by["paypay2611"])[0])
        self.assertFalse(s.gate(by["ck2612"])[0])

    def test_categories(self):
        c = s.categorize
        self.assertEqual(c("対象のチキンを一度に2個買うと50円引き！"), "値引き")
        self.assertEqual(c("お酒を買うと対象のビール50円引きクーポンが当たる！"), "抽選・プレゼント")
        self.assertEqual(c("50円引きクーポンをプレゼント！"), "クーポン")
        self.assertEqual(c("セブンマイルで無料クーポンと交換！"), "クーポン")
        self.assertEqual(c("ステッカー1枚プレゼント！"), "抽選・プレゼント")
        self.assertEqual(c("買うほどランクアップチャレンジ", "app_campaign"), "ポイント")
        self.assertEqual(c("セブン‐イレブン×ちいかわ"), "その他")


class TestCrawl(unittest.TestCase):
    def run_crawl(self, known=None, getter=None):
        return s.crawl(getter or fixture_getter(), TODAY, known)

    def test_recorded_and_excluded(self):
        r = self.run_crawl()
        self.assertTrue(r.complete)
        self.assertEqual((len(r.campaigns), len(r.excluded)), (19, 16))
        by = {c["id"]: c for c in r.campaigns}
        c = by["krlbr2611"]
        self.assertEqual((c["category"], c["start_date"], c["end_date"], c["benefit"]),
                         ("抽選・プレゼント", "2026-11-30", "2026-12-20", "50円引き"))
        self.assertEqual(c["official_url"], "https://www.sej.co.jp/cmp/krlbr2611.html")
        self.assertEqual(c["source_url"], s.LIST_URL)
        self.assertEqual(by["app_suntory2612"]["conditions_note"], "アプリ限定")
        self.assertEqual(by["sntt_sweets2612"]["conditions_note"], "地域限定(島根県・鳥取県)")
        self.assertEqual(by["sauna2611"]["conditions_note"], "地域限定(九州)")
        self.assertEqual((by["burrito2612"]["start_date"], by["burrito2612"]["end_date"]), ("2026-12-11", "2026-12-17"))
        self.assertIsNone(by["okwr"]["end_date"])
        cats = {c["category"] for c in r.campaigns}
        self.assertTrue(cats <= {"値引き", "クーポン", "ポイント", "抽選・プレゼント", "福袋"})

    def test_no_description_or_image_in_records(self):
        for c in self.run_crawl().campaigns:
            self.assertFalse({"description", "image", "img"} & set(c))

    def test_known_records_are_not_refetched(self):
        first = self.run_crawl()
        known = {c["id"]: dict(c, status="active") for c in first.campaigns}
        calls = []
        r = self.run_crawl(known=known, getter=fixture_getter(calls))
        self.assertEqual(calls, [s.LIST_URL])  # 詳細は0件
        self.assertEqual(len(r.campaigns), 19)
        self.assertEqual({c["id"] for c in r.campaigns}, set(known))
        self.assertTrue(r.complete)

    def test_only_unknown_details_are_fetched(self):
        first = self.run_crawl()
        known = {c["id"]: dict(c) for c in first.campaigns if c["id"] != "chkn2612"}
        calls = []
        self.run_crawl(known=known, getter=fixture_getter(calls))
        self.assertEqual(calls, [s.LIST_URL, "https://www.sej.co.jp/cmp/chkn2612.html"])

    def test_detail_404_makes_run_incomplete(self):
        base = fixture_getter()

        def getter(url):
            if url.endswith("/chkn2612.html"):
                raise NotFoundError(url)
            return base(url)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = self.run_crawl(getter=getter)
        self.assertFalse(r.complete)
        self.assertRegex(err.getvalue(), r"\[warn\] seven: 詳細ページが404: .+ \(https://www\.sej\.co\.jp/cmp/chkn2612\.html\)")
        self.assertEqual(len(r.campaigns), 18)
        self.assertTrue(any(x["reason"] == "詳細ページが404" for x in r.excluded))

    def test_unreadable_period_makes_run_incomplete(self):
        base = fixture_getter()

        def getter(url):
            if url.endswith("/chkn2612.html"):
                return "<html><title>x｜セブン‐イレブン</title><body>期間なし</body></html>"
            return base(url)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = self.run_crawl(getter=getter)
        self.assertFalse(r.complete)
        self.assertIn("[warn] seven: 詳細に期間が読めない: ", err.getvalue())
        self.assertIn("/cmp/chkn2612.html", err.getvalue())
        self.assertTrue(any("期間が読めない" in x["reason"] for x in r.excluded))

    def test_request_budget_is_respected(self):
        calls = []
        r = self.run_crawl(getter=fixture_getter(calls))
        self.assertLessEqual(len(calls), s.CHAIN["max_requests_per_run"] - 1)  # robots.txt の分
        old = s.CHAIN["max_requests_per_run"]
        try:
            s.CHAIN["max_requests_per_run"] = 7  # 詳細は5件まで
            calls = []
            r = self.run_crawl(getter=fixture_getter(calls))
            self.assertEqual(len(calls), 6)
            self.assertFalse(r.complete)
            self.assertEqual(len(r.campaigns), 5)
        finally:
            s.CHAIN["max_requests_per_run"] = old

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            s.crawl(lambda url: "<html>メンテナンス中</html>", TODAY)


class TestThroughEngine(unittest.TestCase):
    def test_records_then_skips_details_then_ends(self):
        with TempStore() as store:
            calls = []
            stats = {}
            crawl.run_chain(store, s, fixture_getter(calls), TODAY, {}, stats)
            self.assertEqual(stats["seven"]["new_campaigns"], 19)
            self.assertEqual(stats["seven"]["excluded"], 16)
            self.assertEqual(len(calls), 20)  # 一覧1+詳細19
            calls.clear()
            crawl.run_chain(store, s, fixture_getter(calls), d("2026-12-10"), {}, {})
            self.assertEqual(calls, [s.LIST_URL])
            crawl.run_chain(store, s, fixture_getter(), d("2026-12-11"), {}, {})
            r = store.load("seven", "chkn2612")  # 終了日 12/10
            self.assertEqual((r["status"], r["ended_on"]), ("ended", "2026-12-10"))
            self.assertEqual(store.load("seven", "app_ktb")["status"], "active")  # 終了日なし・一覧に載っている

    def test_offline_mode_reads_fixtures(self):
        g = crawl.OfflineGetter(FIXTURES, [s]).for_chain(s.CHAIN)
        self.assertEqual(g(s.LIST_URL), LIST_HTML)
        self.assertIn("50円引き", g("https://www.sej.co.jp/cmp/chkn2612.html"))
        with self.assertRaises(Exception):
            g("https://www.sej.co.jp/robots.txt")


if __name__ == "__main__":
    unittest.main()
