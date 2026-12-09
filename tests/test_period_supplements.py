"""期間の補足(period_supplements.json)の読み込みと照合のテスト。ネットワーク不使用。"""
import json
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (sys.path の設定)
import campaign_common as cc

SUP = {"chain": "skylark", "official_url": "https://www.skylark.co.jp/campaign2/", "title_contains": "半額クーポン祭り",
       "start_date": "2026-12-03", "end_date": "2026-12-21", "source_url": "https://prtimes.jp/x"}
URL = "https://www.skylark.co.jp/campaign2/"
TITLE = "すかいらーくグループ 年末大感謝半額クーポン祭り"


class TestFind(unittest.TestCase):
    def test_url_and_title_match(self):
        self.assertIs(cc.find_period_supplement("skylark", URL, TITLE, [SUP]), SUP)

    def test_title_mismatch_is_not_applied(self):
        self.assertIsNone(cc.find_period_supplement("skylark", URL, "来春の新メニューキャンペーン", [SUP]))

    def test_url_mismatch_is_not_applied(self):
        self.assertIsNone(cc.find_period_supplement("skylark", "https://www.skylark.co.jp/campaign1/", TITLE, [SUP]))

    def test_chain_mismatch_is_not_applied(self):
        self.assertIsNone(cc.find_period_supplement("cocos", URL, TITLE, [SUP]))

    def test_url_trailing_slash_is_normalized(self):
        self.assertIsNotNone(cc.find_period_supplement("skylark", URL.rstrip("/"), TITLE, [SUP]))

    def test_no_supplements(self):
        self.assertIsNone(cc.find_period_supplement("skylark", URL, TITLE, []))


class TestLoad(unittest.TestCase):
    def _load(self, obj):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "s.json"
            p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            return cc.load_period_supplements(p)

    def test_valid_and_missing_file(self):
        self.assertEqual(self._load({"supplements": [SUP]}), [SUP])
        self.assertEqual(cc.load_period_supplements(Path("/nonexistent/none.json")), [])

    def test_invalid_entries_raise(self):
        bad = [{k: v for k, v in SUP.items() if k != "source_url"},
               {**SUP, "end_date": "2026-12-01"},
               {**SUP, "start_date": "12/03"},
               {**SUP, "source_url": "ftp://x"}]
        for b in bad:
            with self.assertRaises(ValueError):
                self._load({"supplements": [b]})

    def test_repo_file_is_valid(self):
        items = cc.load_period_supplements()
        self.assertTrue(items)
        for it in items:
            self.assertTrue(it.get("checked") and it.get("note"))


if __name__ == "__main__":
    unittest.main()
