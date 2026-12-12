"""サイト生成のスモークテスト: 吉野家の fixture でエンジン→生成を通し、各ページ・feed.json・sitemap が出ることを確認。"""
import json
import re
import unittest
from pathlib import Path
import tempfile

import crawl
import generate_site as g
import helpers
from helpers import FIXTURES, TempStore, d
from chains import yoshinoya as y
import campaign_common as cc

TODAY = d("2026-12-09")


def build(tmp: Path, extra=None, today=TODAY, gen_today=None):
    """吉野家を fixture で巡回して data を作り、docs を生成する。"""
    store = crawl.Store(tmp / "data")
    crawl.run_chain(store, y, lambda u: (FIXTURES / "yoshinoya-campaign.html").read_text(encoding="utf-8"), today, {}, {})
    for rec in extra or []:
        store.save(rec)
    g.set_chains([dict(y.CHAIN)])
    g.generate(tmp / "data", tmp / "docs", gen_today or today)
    return tmp / "docs"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


class TestGenerate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.docs = build(Path(cls._tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_all_pages_exist(self):
        for rel in ("index.html", "chains/index.html", "chains/yoshinoya/index.html", "categories/index.html",
                    "categories/coupon/index.html", "categories/point/index.html", "categories/discount/index.html",
                    "categories/present/index.html", "categories/fukubukuro/index.html", "categories/other/index.html",
                    "ending-soon/index.html", "upcoming/index.html", "ended/index.html", "search-index.json",
                    "sitemap.xml", "robots.txt", "feed.json", "CNAME", ".nojekyll",
                    "campaigns/yoshinoya-nenmatsu-kanshasai_202612.html"):
            self.assertTrue((self.docs / rel).is_file(), rel)
        self.assertEqual(len(list((self.docs / "campaigns").glob("*.html"))), 5)
        self.assertEqual(read(self.docs / "CNAME").strip(), "campaign.netaful.jp")

    def test_chain_page_title_and_item_title(self):
        chain = read(self.docs / "chains/yoshinoya/index.html")
        self.assertIn("<title>吉野家の開催中キャンペーン一覧｜キャンペーンポチ</title>", chain)
        self.assertIn("<h1 class=\"pt\">吉野家の開催中キャンペーン一覧</h1>", chain)
        item = read(self.docs / "campaigns/yoshinoya-nenmatsu-kanshasai_202612.html")
        self.assertIn("<title>公式アプリ限定！「年末感謝祭週替わり」クーポン配信！はいつまで？（吉野家）｜キャンペーンポチ</title>", item)
        self.assertIn("2026年12月28日（月）まで", item)

    def test_itemfacts_and_until_row(self):
        item = read(self.docs / "campaigns/yoshinoya-nenmatsu-kanshasai_202612.html")
        for label in ("チェーン", "カテゴリ", "期間", "いつまで", "対象条件の要点", "公式ページ"):
            self.assertIn(f"<th>{label}</th>", item)

    def test_no_end_date_shows_unannounced(self):
        with tempfile.TemporaryDirectory() as t:
            extra = [{"id": "noend", "chain": "yoshinoya", "title": "ポイント2倍キャンペーン", "category": "ポイント",
                      "start_date": "2026-12-01", "end_date": None, "benefit": "ポイント2倍", "conditions_note": None,
                      "official_url": "https://www.yoshinoya.com/campaign/noend/", "source_url": "https://www.yoshinoya.com/campaign/",
                      "first_seen": "2026-12-09", "last_seen": "2026-12-09", "status": "active"}]
            docs = build(Path(t), extra)
            page = read(docs / "campaigns/yoshinoya-noend.html")
            self.assertIn("<th>いつまで</th><td>公式発表が見当たりません</td>", page)
            # 開催中の一覧では、終了日の無いものは終了日のあるものより後ろ
            top = read(docs / "index.html")
            self.assertLess(top.index("年末感謝祭"), top.index("ポイント2倍キャンペーン"))

    def test_description_text_and_images_never_shown(self):
        with tempfile.TemporaryDirectory() as t:
            extra = [{"id": "d1", "chain": "yoshinoya", "title": "テスト", "category": "その他", "description": "説明文テスト本文",
                      "image": "https://example.test/x.jpg", "official_url": "https://www.yoshinoya.com/campaign/d1/",
                      "source_url": "https://www.yoshinoya.com/campaign/", "first_seen": "2026-12-09", "status": "active"}]
            docs = build(Path(t), extra)
            for f in docs.rglob("*.html"):
                text = read(f)
                self.assertNotIn("説明文テスト本文", text, f)
                self.assertNotIn("<img", text.replace('<img src="/assets/logo.png"', ""), f)
            self.assertNotIn("説明文テスト本文", read(docs / "search-index.json"))

    def test_ga_tag_follows_config_and_ads_present(self):
        top = read(self.docs / "index.html")
        ga = g.CONFIG["ga_measurement_id"]
        if ga:   # 測定IDがあればタグと開示文を出す
            self.assertIn("googletagmanager", top)
            self.assertIn(ga, top)
            self.assertIn("Googleアナリティクス", top)
        else:    # 空ならGAタグを出さない
            self.assertNotIn("googletagmanager", top)
        self.assertIn("pagead2.googlesyndication.com", top)
        self.assertIn("ca-pub-2195959398357532", top)
        self.assertIn("当サイトはGoogle AdSenseを掲載し", top)
        self.assertIn("ファミレスポチ", top)
        self.assertNotIn("キャンペーンポチ<span", top)  # 自サイトは関連サイトに入れない
        self.assertIn("pochi.netaful.jp", top)

    def test_sitemap(self):
        sm = read(self.docs / "sitemap.xml")
        self.assertIn("<loc>https://campaign.netaful.jp/</loc>", sm)
        self.assertIn("<loc>https://campaign.netaful.jp/chains/yoshinoya/</loc>", sm)
        self.assertEqual(sm.count("/campaigns/yoshinoya-"), 5)
        self.assertIn("<loc>https://campaign.netaful.jp/ending-soon/</loc>", sm)

    def test_robots(self):
        r = read(self.docs / "robots.txt")
        self.assertIn("Sitemap: https://campaign.netaful.jp/sitemap.xml", r)
        self.assertIn("GPTBot", r)

    def test_feed_json_format(self):
        feed = json.loads(read(self.docs / "feed.json"))
        self.assertEqual((feed["version"], feed["site"], feed["site_name"], feed["site_url"]),
                         (1, "campaign", "キャンペーンポチ", "https://campaign.netaful.jp/"))
        self.assertRegex(feed["generated"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00$")
        self.assertEqual(len(feed["items"]), 5)
        ids = [i["id"] for i in feed["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        for it in feed["items"]:
            for k in ("id", "title", "url", "date", "source", "source_name"):
                self.assertTrue(it[k], k)
            self.assertTrue(it["id"].startswith("campaign:"))
            self.assertRegex(it["url"], r"^https://campaign\.netaful\.jp/")  # netaful.jp 配下
            self.assertRegex(it["date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertEqual(it["brand"], "吉野家")
            self.assertNotIn("image", it)

    def test_feed_excludes_old_and_ended(self):
        with tempfile.TemporaryDirectory() as t:
            docs = build(Path(t), gen_today=d("2026-12-20"))  # 発見から11日後
            self.assertEqual(json.loads(read(docs / "feed.json"))["items"], [])

    def test_ending_soon_and_upcoming(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            build(tmp)
            # 12/26(あと2日で12/28終了)に生成し直す → まもなく終了に年末感謝祭が入る
            g.generate(tmp / "data", tmp / "docs", d("2026-12-26"))
            soon = read(tmp / "docs/ending-soon/index.html")
            self.assertIn("年末感謝祭", soon)
            self.assertIn("あと2日", soon)
            self.assertNotIn("プリカ", soon)
            # 12/29: 期限切れは終了ページへ(巡回前でも終了扱い)
            g.generate(tmp / "data", tmp / "docs", d("2026-12-29"))
            ended = read(tmp / "docs/ended/index.html")
            self.assertIn("年末感謝祭", ended)
            self.assertNotIn("年末感謝祭", read(tmp / "docs/chains/yoshinoya/index.html").split("終了したキャンペーン")[0])
            # 開始前: 開始日を未来にしたレコード
            extra = {"id": "soon", "chain": "yoshinoya", "title": "近日のクーポン", "category": "クーポン", "start_date": "2027-01-04",
                     "end_date": "2027-01-31", "official_url": "https://www.yoshinoya.com/campaign/soon/",
                     "source_url": "https://www.yoshinoya.com/campaign/", "first_seen": "2026-12-29", "status": "active"}
            crawl.Store(tmp / "data").save(extra)
            g.generate(tmp / "data", tmp / "docs", d("2026-12-29"))
            self.assertIn("近日のクーポン", read(tmp / "docs/upcoming/index.html"))
            self.assertNotIn("近日のクーポン", read(tmp / "docs/index.html"))

    def test_search_index(self):
        idx = json.loads(read(self.docs / "search-index.json"))
        self.assertEqual(len(idx), 5)
        self.assertTrue(all(set(i) >= {"n", "u", "c", "cn", "d", "s"} for i in idx))

    def test_stale_item_pages_are_removed(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            build(tmp)
            (tmp / "docs/campaigns/yoshinoya-old.html").write_text("x", encoding="utf-8")
            g.generate(tmp / "data", tmp / "docs", TODAY)
            self.assertFalse((tmp / "docs/campaigns/yoshinoya-old.html").exists())


class TestStateHelpers(unittest.TestCase):
    def test_state(self):
        base = {"status": "active", "start_date": None, "end_date": None}
        self.assertEqual(g.state_of(base, TODAY), "active")
        self.assertEqual(g.state_of({**base, "end_date": "2026-12-08"}, TODAY), "ended")
        self.assertEqual(g.state_of({**base, "end_date": "2026-12-09"}, TODAY), "active")
        self.assertEqual(g.state_of({**base, "start_date": "2026-12-10"}, TODAY), "upcoming")
        self.assertEqual(g.state_of({**base, "status": "ended"}, TODAY), "ended")

    def test_sort_active_by_end_with_open_ended_last(self):
        items = [{"title": "c", "end_date": None, "start_date": "2026-12-01"}, {"title": "b", "end_date": "2026-12-20"},
                 {"title": "a", "end_date": "2026-12-10"}]
        self.assertEqual([i["title"] for i in g.sort_active(items)], ["a", "b", "c"])


class TestSafeHttpUrl(unittest.TestCase):
    """外部URLは http(s):// のときだけリンクにする（javascript: などは出さない）。"""

    def test_unsafe_scheme_not_linked(self):
        for bad in ("javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1)", "data:text/html,x", "/relative", "//evil.example/x", ""):
            self.assertEqual(g.safe_http_url(bad), "", bad)
            out = g.link_html("ラベル", bad)
            self.assertNotIn("<a ", out, bad)
            self.assertIn("ラベル", out)

    def test_https_linked(self):
        self.assertEqual(g.safe_http_url("https://example.com/a?b=1&c=2"), "https://example.com/a?b=1&c=2")
        out = g.link_html("ラベル", "https://example.com/a?b=1&c=2")
        self.assertIn('<a href="https://example.com/a?b=1&amp;c=2"', out)
        self.assertIn("http://example.com/", g.link_html("x", "http://example.com/"))


if __name__ == "__main__":
    unittest.main()
