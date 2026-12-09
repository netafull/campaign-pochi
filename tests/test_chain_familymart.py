"""ファミリーマートのパーサのテスト(fixture は 2026-12-09 に取得した一覧ページ1枚。ネットワーク不使用)。"""
import unittest

import helpers
from helpers import FIXTURES, TempStore, d
import crawl
from chains import familymart as f

HTML = (FIXTURES / "familymart-campaign.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")


class TestParseList(unittest.TestCase):
    def setUp(self):
        self.entries = f.parse_list(HTML, TODAY)
        self.by = {e["id"]: e for e in self.entries}

    def test_count_and_unique_urls(self):
        self.assertEqual(len(self.entries), 71)
        self.assertEqual(len({e["url"] for e in self.entries}), 71)

    def test_periods(self):
        e = self.by["2612_beerfamikara_cp"]  # 引換期間の注記つき
        self.assertEqual((e["start"], e["end"]), (d("2026-12-08"), d("2026-12-21")))
        e = self.by["2612_chocodarake_cp"]  # 開始日だけ
        self.assertEqual((e["start"], e["end"]), (d("2026-12-01"), None))
        e = self.by["2612_famipay-friend_cp"]  # 年またぎ
        self.assertEqual((e["start"], e["end"]), (d("2026-12-01"), d("2027-02-28")))
        e = self.by["2612_p30th_cp"]  # 時刻つき
        self.assertEqual((e["start"], e["end"]), (d("2026-12-08"), d("2026-12-21")))

    def test_notes_without_dates_have_no_period(self):
        e = self.by["2609_asafamima_cp_mxSa28FC"]  # 「※キャンペーンは予告なく…」だけ
        self.assertEqual((e["start"], e["end"]), (None, None))
        e = self.by["posa-gmgs-cp"]  # 「3日が含まれる月」の日だけの語
        self.assertEqual((e["start"], e["end"]), (None, None))

    def test_tags_and_codes(self):
        self.assertIn("ファミペイ", self.by["2612_famipay-game_cp"]["tags"])
        self.assertEqual(self.by["2612_p30th_cp"]["code"], "3")

    def test_external_ids_are_hashed_and_stable(self):
        ext = [e["id"] for e in self.entries if e["id"].startswith("ext-")]
        self.assertGreater(len(ext), 10)
        again = [e["id"] for e in f.parse_list(HTML, TODAY) if e["id"].startswith("ext-")]
        self.assertEqual(ext, again)

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            f.parse_list("<html><body><h1>メンテナンス中</h1></body></html>", TODAY)

    def test_zero_items_is_empty_list(self):
        self.assertEqual(f.parse_list('<div class="campaignWrap"></div>', TODAY), [])


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.campaigns, self.excluded = f.build(f.parse_list(HTML, TODAY))
        self.by = {c["id"]: c for c in self.campaigns}
        self.ex = {x["title"]: x["reason"] for x in self.excluded}

    def test_counts(self):
        self.assertEqual(len(self.campaigns), 16)
        self.assertEqual(len(self.excluded), 55)

    def test_fields(self):
        c = self.by["2612_colahotsnack_cp"]
        self.assertEqual((c["category"], c["start_date"], c["end_date"], c["benefit"]),
                         ("値引き", "2026-12-01", "2026-12-14", "100円引き"))
        self.assertEqual(c["official_url"], "https://www.family.co.jp/campaign/spot/2612_colahotsnack_cp.html")
        self.assertEqual(c["source_url"], f.LIST_URL)
        c = self.by["2612_famipay-influenza_cp"]
        self.assertEqual((c["category"], c["conditions_note"]), ("クーポン", "ファミペイ対象"))
        c = self.by["2612_p30th_cp"]  # タイトルに語が無い→公式の分類「当たる・もらえる」
        self.assertEqual(c["category"], "抽選・プレゼント")
        self.assertEqual(self.by["2503_famipay-welcome_cp"]["category"], "クーポン")  # クーポンプレゼント
        self.assertEqual(self.by["2611_famipay-stamp_befirst_cp"]["category"], "ポイント")

    def test_categories_are_measures(self):
        self.assertTrue({c["category"] for c in self.campaigns}
                        <= {"値引き", "クーポン", "ポイント", "抽選・プレゼント", "福袋"})

    def test_payment_and_posa_are_excluded(self):
        for t in ("ファミペイ払いするたびに最大1,500円相当のファミマポイントが当たるゲーム",
                  "POSAカード・ピクミンスタンプ", "teppayの利用で20%還元！", "ファミペイ翌月払いステップボーナス",
                  "【dポイント11周年】総額1億円分山分けキャンペーン"):
            self.assertIn("決済系", self.ex[t])
        # URLだけにPOSAがある(タイトルは「還元」)
        self.assertIn("決済系", self.ex["【ファミリーマート限定】金曜日限定10％還元キャンペーン開催中！"])

    def test_weekly_1buy1_is_excluded_but_one_off_item_campaigns_are_kept(self):
        for t in ("ファミマのおトクが止まらない!? 1個買うと、1個もらえる", "ファミペイを提示して1個買うと、1個もらえる！"):
            self.assertIn("週替わり", self.ex[t])
        for cid in ("2023_1buy1-receipt_cp", "famipay_1buy1"):
            self.assertNotIn(cid, self.by)
        # 特定商品の単発キャンペーン(キリンビール2本で1個もらえる)は対象のまま
        self.assertIn("2612_beerfamikara_cp", self.by)
        self.assertIn("2612_p30th_cp", self.by)

    def test_redirects_and_external_are_excluded(self):
        self.assertIn("転送", self.ex["毎週火曜日限定セール"])
        self.assertIn("転送", self.ex["ファミチキブランドページ"])
        self.assertIn("公式サイト外", self.ex["ファミマのおせち 承り中"])
        self.assertIn("公式サイト外", self.ex["ファミマTV 芸人ギャグスロットキャンペーン"])

    def test_purchase_lottery_on_external_site_is_recorded(self):
        ext = [c for c in self.campaigns if c["id"].startswith("ext-")]
        self.assertEqual(len(ext), 2)
        self.assertTrue(all(c["category"] == "抽選・プレゼント" for c in ext))

    def test_undated_measures_are_excluded_with_reason(self):
        for t in ("朝ファミマのコンビ割", "毎週火・金はファミマの「カッキーン！生活応援割」", "生活を応援！挑戦価格！",
                  "【ファミマのアプリ ファミペイ限定】ファミマカフェ回数券"):
            self.assertIn("期間が読めない", self.ex[t])

    def test_products_and_fairs_are_excluded(self):
        for t in ("ファミマがチョコだらけ！", "香る！おむすび新旋風。", "Fami-FEST.2026", "ファミマのやきいも"):
            self.assertIn("施策の語が無い", self.ex[t])

    def test_no_description_or_image_in_records(self):
        for c in self.campaigns:
            self.assertFalse({"description", "image", "img"} & set(c))

    def test_discount_word_makes_a_measure(self):
        html = HTML.replace("ファミマのおトクが止まらない!? 1個買うと、1個もらえる", "新登場の冬スイーツ 100円引き").replace(
            "2023_1buy1-receipt_cp.html", "2612_sweets_cp.html")  # 週替わり企画の枠を別の施策に差し替えて確認
        c = {c["title"]: c for c in f.build(f.parse_list(html, TODAY))[0]}["新登場の冬スイーツ 100円引き"]
        self.assertEqual((c["category"], c["benefit"]), ("値引き", "100円引き"))


class TestDetailPagesHaveNoReadablePeriod(unittest.TestCase):
    """期間が一覧に無い項目の詳細を取らない根拠: 詳細(2件を確認)は画像中心で、本文に日付が無い。"""

    def test_detail_fixtures_have_no_period_text(self):
        import re
        from campaign_common import html_to_text
        for name in ("familymart-asafamima.html", "familymart-seikatsu-ouen.html"):
            text = html_to_text((FIXTURES / name).read_text(encoding="utf-8"))
            self.assertIsNone(re.search(r"\d{1,2}月\d{1,2}日", text), name)


class TestCrawlThroughEngine(unittest.TestCase):
    def test_one_request_and_records(self):
        calls = []

        def getter(url):
            calls.append(url)
            return HTML
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, f, getter, TODAY, {}, stats)
            self.assertEqual(calls, ["https://www.family.co.jp/campaign.html"])
            self.assertEqual(stats["familymart"]["new_campaigns"], 16)
            self.assertEqual(stats["familymart"]["excluded"], 55)
            self.assertEqual(len(s.load_chain("familymart")), 16)

    def test_offline_mode_reads_fixture(self):
        g = crawl.OfflineGetter(FIXTURES, [f]).for_chain(f.CHAIN)
        self.assertEqual(g(f.LIST_URL), HTML)
        with self.assertRaises(Exception):
            g("https://www.family.co.jp/robots.txt")

    def test_ends_after_end_date_and_open_ended_stays(self):
        with TempStore() as s:
            crawl.run_chain(s, f, lambda u: HTML, TODAY, {}, {})
            crawl.run_chain(s, f, lambda u: HTML, d("2026-12-15"), {}, {})
            r = s.load("familymart", "2612_colahotsnack_cp")
            self.assertEqual((r["status"], r["ended_on"]), ("ended", "2026-12-14"))
            self.assertEqual(s.load("familymart", "2612_beerfamikara_cp")["status"], "active")

    def test_weekly_1buy1_is_not_recorded(self):
        """週替わりの「1個買うと、1個もらえる」(一般版・ファミペイ版)は、セブンのプライチと同じく記録しない。"""
        next_week = HTML.replace("12月8日（火） ～ 12月14日（月）", "12月15日（火） ～ 12月21日（月）")
        with TempStore() as s:
            crawl.run_chain(s, f, lambda u: HTML, TODAY, {}, {})
            crawl.run_chain(s, f, lambda u: next_week, d("2026-12-15"), {}, {})
            self.assertIsNone(s.load("familymart", "2023_1buy1-receipt_cp"))
            self.assertIsNone(s.load("familymart", "famipay_1buy1"))


if __name__ == "__main__":
    unittest.main()
