"""すかいらーくパーサのテスト(fixture は 2026-12-09 に取得したページ。ネットワーク不使用)。"""
import unittest

import helpers
from helpers import FIXTURES, TempStore, d
import crawl
from chains import skylark as sk

SKPOINT = (FIXTURES / "skylark-skpoint-campaign.html").read_text(encoding="utf-8")
CAMP1 = (FIXTURES / "skylark-campaign1.html").read_text(encoding="utf-8")
CAMP2 = (FIXTURES / "skylark-campaign2.html").read_text(encoding="utf-8")
TODAY = d("2026-12-09")
PAGES = {sk.SKPOINT_URL: SKPOINT, sk.SLOT_URLS[0]: CAMP1, sk.SLOT_URLS[1]: CAMP2}


class TestSkpoint(unittest.TestCase):
    def test_only_held_section_is_read(self):
        entries = sk.parse_skpoint(SKPOINT, TODAY)
        self.assertEqual(len(entries), 1)  # 終了したキャンペーン9件は読まない
        e = entries[0]
        self.assertEqual((e["start"], e["end"]), (None, d("2026-12-16")))
        self.assertEqual(e["url"], "https://www.skylark.co.jp/skpoint/campaign/rsto_autumn261001.html")
        self.assertIn("第2弾", e["title"])

    def test_record_fields_and_dai_id(self):
        campaigns, excluded = sk.build_skpoint(sk.parse_skpoint(SKPOINT, TODAY))
        self.assertEqual(excluded, [])
        c = campaigns[0]
        self.assertEqual(c["id"], "skpoint-rsto_autumn261001-dai2")  # 第1弾と同じページでも別のキャンペーン
        self.assertEqual((c["category"], c["start_date"], c["end_date"]), ("ポイント", None, "2026-12-16"))
        self.assertEqual(c["conditions_note"], "テイクアウト限定")
        self.assertEqual(c["source_url"], sk.SKPOINT_URL)
        self.assertFalse({"description", "image", "img"} & set(c))

    def test_no_held_campaign_is_empty_list(self):
        i = SKPOINT.index('<div class="campaign-contents-inner">')
        j = SKPOINT.index("<!-- 終了したキャンペーン -->")
        html = SKPOINT[:i] + '<dd class="no-campaigns">現在開催中のキャンペーンはありません</dd>' + SKPOINT[j:]
        self.assertEqual(sk.parse_skpoint(html, TODAY), [])

    def test_commented_out_held_block_is_ignored(self):
        i = SKPOINT.index('<div class="campaign-contents-inner">')
        j = SKPOINT.index("<!-- 終了したキャンペーン -->")
        html = SKPOINT[:i] + "<!-- " + SKPOINT[i:j].replace("<!--", "").replace("-->", "") + " -->" + SKPOINT[j:]
        self.assertEqual(sk.parse_skpoint(html, TODAY), [])

    def test_structure_change_raises(self):
        with self.assertRaises(ValueError):
            sk.parse_skpoint("<html><body>メンテナンス中</body></html>", TODAY)


class TestSlots(unittest.TestCase):
    def test_slot_pages_without_period_are_excluded(self):
        # 補足が無ければ(supplements=[])、画像だけで期間が文字に無い特設ページは記録しない
        for html, url in ((CAMP1, sk.SLOT_URLS[0]), (CAMP2, sk.SLOT_URLS[1])):
            campaigns, excluded = sk.build_slot(sk.parse_slot(html, url, TODAY), [])
            self.assertEqual(campaigns, [])
            self.assertEqual(len(excluded), 1)
            self.assertIn("期間", excluded[0]["reason"])

    def test_half_price_festival_recorded_from_supplement(self):
        c, x = sk.build_slot(sk.parse_slot(CAMP2, sk.SLOT_URLS[1], TODAY))  # 実際の period_supplements.json
        self.assertEqual(x, [])
        r = c[0]
        self.assertEqual(r["title"], "すかいらーくグループ 年末大感謝半額クーポン祭り")
        self.assertEqual((r["category"], r["start_date"], r["end_date"]), ("クーポン", "2026-12-03", "2026-12-21"))
        self.assertEqual(r["benefit"], "14ブランドの対象97品が半額")
        self.assertIn("しゃぶ葉", r["conditions_note"])
        self.assertEqual(len(r["brands"]), 14)
        self.assertEqual(r["official_url"], sk.SLOT_URLS[1])
        self.assertEqual(r["source_url"], "https://prtimes.jp/main/html/rd/p/000000768.000017486.html")

    def test_campaign1_stays_excluded_with_real_supplements(self):
        c, x = sk.build_slot(sk.parse_slot(CAMP1, sk.SLOT_URLS[0], TODAY))
        self.assertEqual(c, [])
        self.assertEqual(len(x), 1)

    def test_page_period_wins_over_supplement(self):
        html = CAMP2.replace("年末大感謝！すかいらーくグループ合同の半額クーポン祭りが開催。",
                             "年末大感謝！2026年12月5日～12月19日、すかいらーくグループ合同の半額クーポン祭りが開催。")
        c, _ = sk.build_slot(sk.parse_slot(html, sk.SLOT_URLS[1], TODAY))
        self.assertEqual((c[0]["start_date"], c[0]["end_date"]), ("2026-12-05", "2026-12-19"))
        self.assertEqual(c[0]["source_url"], sk.SLOT_URLS[1])  # 補足のリリースURLは使わない

    def test_brands_read_from_menu_images(self):
        e = sk.parse_slot(CAMP2, sk.SLOT_URLS[1], TODAY)
        self.assertEqual(len(e["brands"]), 14)
        self.assertEqual(e["brands"][:3], ["ガスト", "バーミヤン", "しゃぶ葉"])
        self.assertEqual(e["title"], "すかいらーくグループ 年末大感謝半額クーポン祭り")

    def test_slot_with_period_in_description_is_recorded_with_brands(self):
        html = CAMP2.replace("年末大感謝！すかいらーくグループ合同の半額クーポン祭りが開催。",
                             "年末大感謝！2026年12月3日～12月21日、すかいらーくグループ合同の半額クーポン祭りが開催。")
        campaigns, excluded = sk.build_slot(sk.parse_slot(html, sk.SLOT_URLS[1], TODAY))
        self.assertEqual(excluded, [])
        c = campaigns[0]
        self.assertEqual((c["category"], c["start_date"], c["end_date"]), ("クーポン", "2026-12-03", "2026-12-21"))
        self.assertEqual(len(c["brands"]), 14)
        self.assertTrue(c["id"].startswith("grp-"))
        self.assertEqual(c["official_url"], sk.SLOT_URLS[1])

    def test_slot_without_measure_word_is_excluded(self):
        # 期間は読めるが、名前にも説明にも施策の語が無い(商品の特集)→ 記録しない
        html = ('<html><head><meta property="og:title" content="冬の新メニュー特集｜すかいらーくグループ">'
                '<meta name="description" content="2026年12月3日～12月21日、冬の新メニューが登場します。"></head></html>')
        campaigns, excluded = sk.build_slot(sk.parse_slot(html, sk.SLOT_URLS[1], TODAY))
        self.assertEqual(campaigns, [])
        self.assertIn("施策の語が無い", excluded[0]["reason"])

    def test_slot_without_title_raises(self):
        with self.assertRaises(ValueError):
            sk.parse_slot("<html><body></body></html>", sk.SLOT_URLS[0], TODAY)


class TestCrawlThroughEngine(unittest.TestCase):
    def test_crawl_requests_and_records(self):
        calls = []

        def getter(url):
            calls.append(url)
            return PAGES[url]
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, sk, getter, TODAY, {}, stats)
            self.assertEqual(calls, [sk.SKPOINT_URL] + sk.SLOT_URLS)
            self.assertEqual(stats["skylark"]["new_campaigns"], 2)
            self.assertEqual(stats["skylark"]["excluded"], 1)
            self.assertNotIn("error", stats["skylark"])

    def test_forbidden_hosts_are_not_used(self):
        for url in list(sk.FIXTURE_MAP) + [sk.CHAIN["base_url"], sk.CHAIN["official_url"]]:
            self.assertNotIn("corp.skylark", url)
            self.assertNotIn("takeout.skylark", url)
            self.assertTrue(url.startswith("https://www.skylark.co.jp"))

    def test_missing_slot_page_is_skipped(self):
        def getter(url):
            if url == sk.SLOT_URLS[0]:
                raise sk.NotFoundError("404")
            return PAGES[url]
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, sk, getter, TODAY, {}, stats)
            self.assertEqual(stats["skylark"]["new_campaigns"], 2)
            self.assertNotIn("error", stats["skylark"])

    def test_ends_after_end_date(self):
        with TempStore() as s:
            crawl.run_chain(s, sk, lambda u: PAGES[u], TODAY, {}, {})
            crawl.run_chain(s, sk, lambda u: PAGES[u], d("2026-12-17"), {}, {})
            r = s.load("skylark", "skpoint-rsto_autumn261001-dai2")
            self.assertEqual((r["status"], r["ended_on"]), ("ended", "2026-12-16"))

    def test_offline_mode_reads_fixtures(self):
        g = crawl.OfflineGetter(FIXTURES, [sk]).for_chain(sk.CHAIN)
        self.assertEqual(g(sk.SKPOINT_URL), SKPOINT)


if __name__ == "__main__":
    unittest.main()
