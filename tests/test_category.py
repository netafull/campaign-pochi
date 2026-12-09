import unittest

import helpers  # noqa: F401
from campaign_common import extract_benefit, extract_conditions, infer_category


class TestCategory(unittest.TestCase):
    def test_categories(self):
        cases = {
            "公式アプリ限定！「年末感謝祭週替わり」クーポン配信！": "クーポン",
            "「吉野家プリカ」ボーナスチャージが通常2％から10％に増額！": "ポイント",
            "LYPプレミアム会員ならPayPayポイント最大5%戻ってくる": "ポイント",
            "冷凍商品2品の購入レシートで205名様にオリジナルグッズが当たる！": "抽選・プレゼント",
            "新春福袋の予約受付": "福袋",
            "牛すき祭 税込100円引き": "値引き",
            "ワッパーセット半額": "値引き",
            "新商品「○○丼」登場": "その他",
            "牛丼の具12袋を好きなサイクルでお届け！お得価格で送料込み♪": "その他",
        }
        for title, cat in cases.items():
            self.assertEqual(infer_category(title), cat, title)

    def test_priority_present_over_point_and_coupon(self):
        self.assertEqual(infer_category("PayPayポイントが当たる"), "抽選・プレゼント")
        self.assertEqual(infer_category("クーポンが当たるくじ"), "抽選・プレゼント")

    def test_body_is_used(self):
        self.assertEqual(infer_category("お知らせ", "全品100円引き"), "値引き")


class TestFacts(unittest.TestCase):
    def test_benefit(self):
        self.assertEqual(extract_benefit("ボーナスチャージが通常2％から10％に増額！"), "2%から10%に増額")
        self.assertEqual(extract_benefit("PayPayポイント最大5%戻ってくる"), "最大5%戻ってくる")
        self.assertEqual(extract_benefit("税込100円引き"), "100円引き")
        self.assertEqual(extract_benefit("205名様にオリジナルグッズが当たる"), "205名様に当たる")
        self.assertIsNone(extract_benefit("クーポン配信中"))

    def test_conditions(self):
        self.assertEqual(extract_conditions("公式アプリ限定！クーポン配信"), "公式アプリ限定")
        self.assertEqual(extract_conditions("LYPプレミアム会員ならポイント"), "LYPプレミアム会員")
        self.assertIsNone(extract_conditions("クーポン配信中"))


if __name__ == "__main__":
    unittest.main()
