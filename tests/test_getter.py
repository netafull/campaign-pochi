"""取得器(リクエスト上限・3秒間隔・robots.txt・偽装UAなし)とチェーン登録のテスト。"""
import unittest

import chain_registry
import crawl
import helpers
from fetch import BlockedError, NotFoundError
from helpers import fake_chain


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.t

    def sleep(self, n):
        self.sleeps.append(n)
        self.t += n


def make_getter(responses, clock=None):
    clock = clock or Clock()
    calls = []

    def fetcher(url, ua):
        calls.append((url, ua))
        r = responses.get(url)
        if isinstance(r, Exception):
            raise r
        if r is None:
            raise NotFoundError(url)
        return r
    return crawl.Getter(fetcher=fetcher, sleep=clock.sleep, monotonic=clock.monotonic), calls, clock


CHAIN = {"slug": "x", "max_requests_per_run": 3}
URL = "https://example.test/campaign/"


class TestGetter(unittest.TestCase):
    def test_robots_404_allows_and_ua_is_honest(self):
        g, calls, _ = make_getter({URL: "<html>ok</html>"})
        self.assertEqual(g.for_chain(CHAIN)(URL), "<html>ok</html>")
        self.assertEqual([c[0] for c in calls], ["https://example.test/robots.txt", URL])
        self.assertTrue(all(c[1] == "CampaignPochi/1.0 (+https://campaign.netaful.jp/)" for c in calls))

    def test_robots_checked_once_per_host(self):
        g, calls, _ = make_getter({URL: "a", "https://example.test/b/": "b"})
        get = g.for_chain(CHAIN)
        get(URL)
        get("https://example.test/b/")
        self.assertEqual(sum(1 for c in calls if c[0].endswith("/robots.txt")), 1)

    def test_robots_disallow(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": "User-agent: *\nDisallow: /campaign/\n", URL: "x"})
        with self.assertRaises(crawl.RobotsDisallowedError):
            g.for_chain(CHAIN)(URL)

    def test_html_robots_is_treated_as_missing(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": "<!doctype html><html>...</html>", URL: "x"})
        self.assertEqual(g.for_chain(CHAIN)(URL), "x")

    def test_request_limit_counts_robots(self):
        g, _, _ = make_getter({URL: "a", "https://example.test/2": "b", "https://example.test/3": "c"})
        get = g.for_chain(CHAIN)  # 上限3 = robots + 2
        get(URL)
        get("https://example.test/2")
        with self.assertRaises(crawl.RequestLimitError):
            get("https://example.test/3")

    def test_same_host_interval_at_least_3_seconds(self):
        g, _, clock = make_getter({URL: "a", "https://example.test/2": "b"})
        get = g.for_chain({"slug": "x", "max_requests_per_run": 9, "request_interval_seconds": 1})  # 1秒指定でも3秒に引き上げ
        get(URL)
        get("https://example.test/2")
        self.assertTrue(clock.sleeps and all(s >= 2.999 for s in clock.sleeps), clock.sleeps)
        self.assertGreaterEqual(clock.t, 6.0 - 0.001)  # robots→一覧→2枚目で最低6秒

    def test_blocked_is_not_bypassed(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": BlockedError("HTTP 403")})
        with self.assertRaises(BlockedError):
            g.for_chain(CHAIN)(URL)

    def test_robots_403_is_treated_as_missing_rfc9309(self):
        """ココスのようにrobots.txtが403を返すサイトは、robots.txt無し(全許可)として一覧を取りに行く。"""
        g, calls, _ = make_getter({"https://example.test/robots.txt": BlockedError("HTTP 403", status=403), URL: "ok"})
        self.assertEqual(g.for_chain(CHAIN)(URL), "ok")
        self.assertEqual([c[0] for c in calls], ["https://example.test/robots.txt", URL])

    def test_robots_401_is_treated_as_missing(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": BlockedError("HTTP 401", status=401), URL: "ok"})
        self.assertEqual(g.for_chain(CHAIN)(URL), "ok")

    def test_robots_429_still_blocks(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": BlockedError("HTTP 429", status=429), URL: "ok"})
        with self.assertRaises(BlockedError):
            g.for_chain(CHAIN)(URL)

    def test_robots_challenge_page_still_blocks(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": BlockedError("challenge page detected"), URL: "ok"})
        with self.assertRaises(BlockedError):
            g.for_chain(CHAIN)(URL)

    def test_robots_request_limit_still_stops(self):
        g, _, _ = make_getter({URL: "a"})
        with self.assertRaises(crawl.RequestLimitError):
            g.for_chain({"slug": "x", "max_requests_per_run": 1})(URL)  # robots.txt で上限に達する

    def test_page_403_is_still_blocked_even_if_robots_403(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": BlockedError("HTTP 403", status=403),
                               URL: BlockedError("HTTP 403", status=403)})
        with self.assertRaises(BlockedError):
            g.for_chain(CHAIN)(URL)

    def test_fetch_carries_http_status(self):
        import io
        import urllib.error
        from unittest import mock

        import fetch as fetch_mod
        for code, exc in ((403, BlockedError), (401, BlockedError), (429, BlockedError), (404, NotFoundError)):
            err = urllib.error.HTTPError(URL, code, "x", {}, io.BytesIO(b""))
            with mock.patch.object(fetch_mod.urllib.request, "urlopen", side_effect=err):
                with self.assertRaises(exc) as cm:
                    fetch_mod.fetch(URL, "ua")
            if exc is BlockedError:
                self.assertEqual(cm.exception.status, code)

    def test_run_chain_marks_robots_as_list_failed(self):
        g, _, _ = make_getter({"https://example.test/robots.txt": "User-agent: *\nDisallow: /\n"})
        m = fake_chain()
        m.crawl = lambda getter, today: getter(URL)
        with helpers.TempStore() as s:
            stats = {}
            crawl.run_chain(s, m, g.for_chain(CHAIN), helpers.d("2026-12-09"), {}, stats)
            self.assertTrue(stats["fake"]["robots_disallowed"])
            self.assertEqual(crawl.collect_problems(stats)["list_failed"], ["fake"])


class TestRegistry(unittest.TestCase):
    def test_real_chains_load(self):
        slugs = [m.CHAIN["slug"] for m in chain_registry.load_chains()]
        self.assertIn("yoshinoya", slugs)
        for m in chain_registry.load_chains():
            self.assertLessEqual(m.CHAIN["max_requests_per_run"], 50)

    def test_chain_colors_and_orders_are_unique_and_readable(self):
        """色(ライト/ダーク)・表示順がチェーン間で重ならず、バッジの文字(ライト=白、ダーク=#17130f)が読める。"""
        def lum(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contrast(a, b):
            hi, lo = sorted((lum(a), lum(b)), reverse=True)
            return (hi + 0.05) / (lo + 0.05)
        chains = [m.CHAIN for m in chain_registry.load_chains()]
        self.assertEqual(len({c["order"] for c in chains}), len(chains))
        self.assertEqual(len({c["color"].lower() for c in chains}), len(chains))
        self.assertEqual(len({c["color_dark"].lower() for c in chains}), len(chains))
        for c in chains:
            self.assertGreaterEqual(contrast(c["color"], "#ffffff"), 4.5, c["slug"])
            self.assertGreaterEqual(contrast(c["color_dark"], "#17130f"), 4.5, c["slug"])
            self.assertNotIn(c["color"].lower(), ("#5e35b1",))  # サイトのアクセント色と被らない
            self.assertNotIn(c["color_dark"].lower(), ("#b39ddb",))

    def test_validation(self):
        chain_registry.validate_chain_module(fake_chain("fake"), "fake")
        for over, name in (({"color": "red"}, "color"), ({"base_url": "http://x"}, "https"), ({"max_requests_per_run": 0}, "1以上")):
            with self.assertRaises(ValueError, msg=name):
                chain_registry.validate_chain_module(fake_chain("fake", **over), "fake")
        with self.assertRaises(ValueError):
            chain_registry.validate_chain_module(fake_chain("other"), "fake")  # slug とファイル名の不一致
        bad = fake_chain("fake")
        del bad.crawl
        with self.assertRaises(ValueError):
            chain_registry.validate_chain_module(bad, "fake")

    def test_known_param_is_passed_only_when_accepted(self):
        got = {}

        def with_known(getter, today, known):
            got["known"] = known
            from campaign_common import CrawlResult
            return CrawlResult(True, [])
        m = fake_chain()
        m.crawl = with_known
        with helpers.TempStore() as s:
            crawl.run_chain(s, m, lambda u: "", helpers.d("2026-12-09"), {}, {})
        self.assertEqual(got["known"], {})

    def test_dropping_a_file_into_chains_adds_a_chain(self):
        """chains/ にファイルを置くだけで巡回・生成の対象になる(共通ファイルの編集は不要)。"""
        import importlib
        import sys
        path = chain_registry.CHAINS_DIR / "zzplugin.py"
        path.write_text(
            'from campaign_common import CrawlResult\n'
            'CHAIN = {"slug": "zzplugin", "name": "仮チェーン", "base_url": "https://example.test", '
            '"color": "#123456", "color_dark": "#ABCDEF", "max_requests_per_run": 3, "order": 999}\n'
            'def crawl(getter, today):\n'
            '    return CrawlResult(True, [{"id": "p1", "title": "仮のクーポン配信", "official_url": "https://example.test/p1/"}])\n',
            encoding="utf-8")
        try:
            importlib.invalidate_caches()
            slugs = [m.CHAIN["slug"] for m in chain_registry.load_chains()]
            self.assertEqual(slugs[-1], "zzplugin")  # order=999 で最後
            with helpers.TempStore() as s:
                rc = crawl.main(["zzplugin"], getter_factory=crawl.OfflineGetter(helpers.FIXTURES, []), store=s,
                                today=helpers.d("2026-12-09"))
                self.assertEqual(rc, 0)
                self.assertEqual(s.load("zzplugin", "p1")["category"], "クーポン")
        finally:
            path.unlink()
            sys.modules.pop("chains.zzplugin", None)
            cache = chain_registry.CHAINS_DIR / "__pycache__"
            for f in cache.glob("zzplugin*"):
                f.unlink()
        self.assertNotIn("zzplugin", [m.CHAIN["slug"] for m in chain_registry.load_chains()])


if __name__ == "__main__":
    unittest.main()
