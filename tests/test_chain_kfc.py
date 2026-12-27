"""ケンタッキーのテスト(fixture は 2026-12-27 に取得。ネットワーク不使用)。"""
import unittest

from helpers import FIXTURES, TempStore, d
import crawl
from chains import kfc as K

TODAY = d("2026-12-27")


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def getter_from_fixtures(calls):
    def g(url):
        calls.append(url)
        return read(K.FIXTURE_MAP[url])
    return g


class TestList(unittest.TestCase):
    def test_own_and_partner(self):
        own, partner = K.parse_list(read("kfc-campaigns.html"))
        self.assertEqual([(x["kind"], x["slug"]) for x in own], [("lp", "kfcdelivery"), ("lp", "vpoint"), ("lp", "enoteca")])
        self.assertEqual(own[2]["title"], "【ENOTECA】オンライン割引クーポンプレゼント")
        self.assertEqual(len(partner), 7)
        self.assertTrue(all(not p["url"].startswith(K.BASE) for p in partner))

    def test_structure_change_and_zero(self):
        with self.assertRaises(ValueError):
            K.parse_list("<html><body>メンテナンス中</body></html>")
        self.assertEqual(K.parse_list('<div aria-label="キャンペーン・お知らせ"></div><main></main>'), ([], []))


class TestDetail(unittest.TestCase):
    def test_period_in_payload_alt(self):
        # 埋め込みデータの画像代替テキスト「配布期間：2026年5月1日(金)～ 2026年12月31日(木)」
        self.assertEqual(K.parse_period_from_detail(read("kfc-lp-enoteca.html"), TODAY), (d("2026-05-01"), d("2026-12-31")))

    def test_no_labeled_period(self):
        # ポイントの有効期限(2027年4月30日)はラベルつきの期間ではないので読まない
        self.assertEqual(K.parse_period_from_detail(read("kfc-lp-vpoint.html"), TODAY), (None, None))


class TestCrawl(unittest.TestCase):
    def test_recorded_and_excluded(self):
        calls = []
        r = K.crawl(getter_from_fixtures(calls), TODAY)
        self.assertTrue(r.complete)
        self.assertEqual(len(r.campaigns), 1)
        c = r.campaigns[0]
        self.assertEqual((c["id"], c["category"], c["start_date"], c["end_date"]),
                         ("lp-enoteca-202605", "クーポン", "2026-05-01", "2026-12-31"))
        reasons = [x["reason"] for x in r.excluded]
        self.assertEqual(sum("提携" in x for x in reasons), 7)
        self.assertEqual(len(r.excluded), 9)  # 提携7 + デリバリー(施策の語なし) + Vポイント(他社ポイント)
        self.assertEqual(calls, [K.LIST_URL, K.BASE + "/lp/enoteca"])  # 除外した項目の特設は取らない
        self.assertFalse({"description", "image"} & set(c))

    def test_no_period_is_excluded(self):
        html = read("kfc-campaigns.html").replace("【ENOTECA】オンライン割引クーポンプレゼント", "オンライン割引クーポンプレゼント")
        r = K.crawl(lambda u: html if u == K.LIST_URL else read("kfc-lp-vpoint.html"), TODAY)
        self.assertEqual(r.campaigns, [])
        self.assertTrue(any("期間の欄が読めない" in x["reason"] for x in r.excluded))

    def test_request_budget(self):
        self.assertLessEqual(1 + 1 + K.MAX_DETAILS, K.CHAIN["max_requests_per_run"])
        self.assertGreaterEqual(K.CHAIN["request_interval_seconds"], 8)


class TestThroughEngine(unittest.TestCase):
    def test_record_and_end_by_date(self):
        with TempStore() as s:
            stats = {}
            crawl.run_chain(s, K, getter_from_fixtures([]), TODAY, {}, stats)
            self.assertEqual(stats["kfc"]["new_campaigns"], 1)
            crawl.run_chain(s, K, getter_from_fixtures([]), d("2027-01-01"), {}, {})
            self.assertEqual(s.load("kfc", "lp-enoteca-202605")["status"], "ended")

    def test_offline_getter(self):
        g = crawl.OfflineGetter(FIXTURES, [K]).for_chain(K.CHAIN)
        self.assertEqual(g(K.LIST_URL), read("kfc-campaigns.html"))


if __name__ == "__main__":
    unittest.main()
