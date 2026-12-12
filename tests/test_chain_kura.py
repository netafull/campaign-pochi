"""くら寿司パーサのテスト(fixture は 2026-12-09 に取得した公式プレスリリースの一覧と詳細。ネットワーク不使用)。"""
import unittest

import helpers
from helpers import FIXTURES, TempStore, d
import crawl
from chains import kura as k

LIST = (FIXTURES / "kura-author-2026.html").read_text(encoding="utf-8")
PR_SUN = (FIXTURES / "kura-pr-009220.html").read_text(encoding="utf-8")   # サンエックス コラボキャンペーン
PR_KANI = (FIXTURES / "kura-pr-009225.html").read_text(encoding="utf-8")  # かにフェア + QRクーポン
PR_BIKKURA = (FIXTURES / "kura-pr-007468.html").read_text(encoding="utf-8")  # ビッくらポン割引券
TODAY = d("2026-12-09")
YEAR_URL = k.YEAR_URL.format(year=2026)
SUN_URL = k.BASE + "/author/009220.html"
KANI_URL = k.BASE + "/author/009225.html"


def detail(text: str) -> str:
    """本文だけを差し替えた最小の詳細ページ(取得対象外の項目に使う)。"""
    return ('<html><body><main><section class="popup-content"><div class="section-body">'
            f'<div class="post_content"><p>{text}</p></div></div></section></main></body></html>')


def entry(eid="009999", title="テストキャンペーン", date="2026-12-01"):
    return {"id": eid, "url": f"{k.BASE}/author/{eid}.html", "title": title, "date": d(date)}


class TestParseList(unittest.TestCase):
    def test_counts_and_fields(self):
        items = k.parse_list(LIST)
        self.assertEqual(len(items), 65)
        first = items[0]
        self.assertEqual((first["id"], first["date"]), ("009225", d("2026-12-07")))
        self.assertEqual(first["url"], KANI_URL)
        self.assertIn("「かに」フェア", first["title"])

    def test_candidates_are_titles_with_measure_words(self):
        cands = [e["id"] for e in k.parse_list(LIST) if k.is_candidate(e)]
        self.assertEqual(len(cands), 17)
        self.assertIn("009220", cands)
        # 新商品・出店・提携だけのリリース(ミャクミャクのコラボセット等)は候補にならない
        self.assertNotIn("009223", cands)

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            k.parse_list("<html><body>メンテナンス中</body></html>")

    def test_zero_items_is_empty_list(self):
        self.assertEqual(k.parse_list('<main><div class="list-release"></div></main>'), [])


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.items = {e["id"]: e for e in k.parse_list(LIST)}

    def test_collab_campaign_with_presents(self):
        rec, why = k.evaluate(self.items["009220"], k.detail_text(PR_SUN), TODAY)
        self.assertEqual(why, "")
        self.assertEqual(rec["id"], "pr-009220")
        self.assertEqual(rec["title"], "「サンエックスユニバース」コラボキャンペーン")
        self.assertEqual((rec["category"], rec["start_date"], rec["end_date"]),
                         ("抽選・プレゼント", "2026-12-10", "2026-12-31"))
        self.assertEqual(rec["conditions_note"], "税込3,000円のお会計ごと")
        self.assertEqual(rec["official_url"], SUN_URL)

    def test_qr_coupon_tied_to_fair(self):
        rec, why = k.evaluate(self.items["009225"], k.detail_text(PR_KANI), TODAY)
        self.assertEqual(why, "")
        self.assertEqual(rec["title"], "「かに」フェア連動 QRクーポン")
        self.assertEqual((rec["category"], rec["start_date"], rec["end_date"]), ("クーポン", "2026-12-10", "2026-12-23"))
        self.assertEqual(rec["benefit"], "対象商品が一皿無料")
        self.assertIn("1会計税込1,000円以上", rec["conditions_note"])

    def test_old_release_year_is_inferred_from_release_date(self):
        # 今日(12月)に近い年ではなく、公開日(4月)に近い年で読む → 2026年5月
        e = entry("007468", self.items["007468"]["title"], "2026-04-28")
        rec, _ = k.evaluate(e, k.detail_text(PR_BIKKURA), TODAY)
        self.assertEqual((rec["start_date"], rec["end_date"]), ("2026-05-08", "2026-05-14"))
        self.assertEqual(rec["category"], "抽選・プレゼント")

    def test_period_from_title_when_no_label_and_no_end(self):
        e = entry(title="くら寿司×テスト コラボキャンペーン ～12月10日（木）から全国で開催～")
        rec, _ = k.evaluate(e, k.detail_text(detail("お会計ごとにプレゼントします。")), TODAY)
        self.assertEqual((rec["start_date"], rec["end_date"]), ("2026-12-10", None))

    def test_no_end_and_old_release_is_excluded(self):
        e = entry(title="くら寿司×テスト コラボキャンペーン ～10月1日（木）から全国で開催～", date="2026-09-25")
        rec, why = k.evaluate(e, k.detail_text(detail("プレゼントします。")), TODAY)
        self.assertIsNone(rec)
        self.assertIn("日を過ぎた", why)

    def test_product_only_campaign_is_excluded(self):
        # 名前に「キャンペーン」があっても、本文に施策の中身(プレゼント・クーポン等)が無ければ商品紹介
        e = entry(title="くら寿司×テスト コラボキャンペーン ～12月10日（木）から～")
        rec, why = k.evaluate(e, k.detail_text(detail("コラボメニューを販売します。販売期間：12月10日(木)～12月31日(木)")), TODAY)
        self.assertIsNone(rec)
        self.assertIn("施策の中身", why)

    def test_no_period_is_excluded(self):
        e = entry(title="テストプレゼントキャンペーン")
        rec, why = k.evaluate(e, k.detail_text(detail("抽選でプレゼントします。")), TODAY)
        self.assertIsNone(rec)
        self.assertIn("期間", why)

    def test_detail_structure_change_raises(self):
        with self.assertRaises(ValueError):
            k.detail_text("<html><body>no content</body></html>")

    def test_short_title(self):
        self.assertEqual(k.short_title("お客様を笑顔に！ くら寿司×よしもと漫才劇場コラボキャンペーン ―11月13日（金）より―"),
                         "くら寿司×よしもと漫才劇場コラボキャンペーン")
        self.assertEqual(k.short_title("説明だけの見出し"), "説明だけの見出し")

    def test_no_description_or_image_in_records(self):
        rec, _ = k.evaluate(self.items["009220"], k.detail_text(PR_SUN), TODAY)
        self.assertFalse({"description", "image", "img", "body"} & set(rec))


def make_getter(calls):
    pages = {YEAR_URL: LIST, SUN_URL: PR_SUN, KANI_URL: PR_KANI}

    def getter(url):
        calls.append(url)
        if url in pages:
            return pages[url]
        return detail("新メニューを販売します。")  # 取得対象の他の項目は商品紹介として除外される
    return getter


class TestCrawlThroughEngine(unittest.TestCase):
    def test_first_run_fetches_list_and_window_candidates(self):
        calls = []
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, k, make_getter(calls), TODAY, {}, stats)
            self.assertEqual(calls[0], YEAR_URL)
            # 直近35日(2026-11-04以降)の候補は5件
            self.assertEqual(len(calls), 1 + 5)
            self.assertLessEqual(len(calls), k.CHAIN["max_requests_per_run"] - 1)  # robots.txt の1回ぶんを残す
            self.assertEqual(stats["kura"]["new_campaigns"], 2)
            self.assertEqual(stats["kura"]["excluded"], 3)
            self.assertTrue(stats["kura"]["list_ok"])
            self.assertEqual({r["id"] for r in s.load_chain("kura")}, {"pr-009220", "pr-009225"})

    def test_known_items_are_not_refetched(self):
        with TempStore() as s:
            crawl.run_chain(s, k, make_getter([]), TODAY, {}, {})
            calls = []
            crawl.run_chain(s, k, make_getter(calls), d("2026-12-10"), {}, {})
            # 記録済みの2件は取り直さない。除外された3件は毎回取り直す(今日の単純な設計)
            self.assertNotIn(SUN_URL, calls)
            self.assertNotIn(KANI_URL, calls)
            self.assertEqual({r["id"] for r in s.load_chain("kura")}, {"pr-009220", "pr-009225"})

    def test_ends_after_end_date(self):
        with TempStore() as s:
            crawl.run_chain(s, k, make_getter([]), TODAY, {}, {})
            crawl.run_chain(s, k, make_getter([]), d("2026-12-24"), {}, {})
            r = s.load("kura", "pr-009225")
            self.assertEqual((r["status"], r["ended_on"]), ("ended", "2026-12-23"))

    def test_detail_cap_marks_incomplete(self):
        calls = []
        orig = k.DETAIL_CAP
        k.DETAIL_CAP = 3
        try:
            with TempStore() as s:
                stats = {}
                crawl.run_chain(s, k, make_getter(calls), TODAY, {}, stats)
                self.assertEqual(len(calls), 1 + 3)
                self.assertFalse(stats["kura"]["list_ok"])
        finally:
            k.DETAIL_CAP = orig

    def test_404_detail_is_skipped(self):
        def getter(url):
            if url == YEAR_URL:
                return LIST
            raise k.NotFoundError("404")
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, k, getter, TODAY, {}, stats)
            self.assertNotIn("error", stats["kura"])
            self.assertEqual(stats["kura"]["new_campaigns"], 0)

    def test_january_also_reads_previous_year(self):
        calls = []

        def getter(url):
            calls.append(url)
            return LIST if "/author/20" in url else detail("新メニュー")
        with TempStore() as s:
            crawl.run_chain(s, k, getter, d("2027-01-05"), {}, {})
        self.assertIn(k.YEAR_URL.format(year=2027), calls)
        self.assertIn(k.YEAR_URL.format(year=2026), calls)

    def test_only_official_japanese_host(self):
        for url in list(k.FIXTURE_MAP) + [k.CHAIN["base_url"], k.CHAIN["official_url"]]:
            self.assertTrue(url.startswith("https://www.kurasushi.co.jp"))

    def test_offline_mode_reads_fixture(self):
        g = crawl.OfflineGetter(FIXTURES, [k]).for_chain(k.CHAIN)
        self.assertEqual(g(YEAR_URL), LIST)


class TestYearStartListMissing(unittest.TestCase):
    """1月に今年の一覧が404でも前年分で続行し、それ以外の404は例外のまま。"""

    def _getter(self, missing):
        def g(url):
            if url in missing:
                raise k.NotFoundError(url)
            if url in (k.YEAR_URL.format(year=2026), k.YEAR_URL.format(year=2027)):
                return LIST
            return detail("新メニューを販売します。")
        return g

    def test_january_this_year_404_continues_with_previous_year(self):
        r = k.crawl(self._getter({k.YEAR_URL.format(year=2027)}), d("2027-01-05"), {})
        self.assertGreater(len(r.campaigns) + len(r.excluded), 0)  # 前年分が処理された
        self.assertFalse(r.complete)  # 404の理由が区別できないので終了判定はしない
        self.assertIn("404", r.note)

    def test_previous_year_404_still_raises(self):
        with self.assertRaises(k.NotFoundError):
            k.crawl(self._getter({k.YEAR_URL.format(year=2026)}), d("2027-01-05"), {})

    def test_non_january_this_year_404_still_raises(self):
        with self.assertRaises(k.NotFoundError):
            k.crawl(self._getter({k.YEAR_URL.format(year=2027)}), d("2027-02-05"), {})
        with self.assertRaises(k.NotFoundError):
            k.crawl(self._getter({k.YEAR_URL.format(year=2026)}), TODAY, {})

    def test_normal_run_has_no_note(self):
        r = k.crawl(self._getter(set()), TODAY, {})
        self.assertEqual(r.note, "")


if __name__ == "__main__":
    unittest.main()
