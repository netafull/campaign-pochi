"""エンジン(終了判定・2回消失・失敗時に判定しない・歯止め・end_date)のテスト。"""
import unittest

import crawl
import helpers
from helpers import TempStore, camp, fake_chain, rec, run_day
from fetch import BlockedError


class TestNewAndRefresh(unittest.TestCase):
    def test_first_run_records_everything_and_baseline(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp(f"a{i}") for i in range(30)]  # 初回は件数が多くても歯止めの対象外
            st = run_day(s, m, "2026-12-09")
            self.assertEqual(st["new_campaigns"], 30)
            self.assertEqual(len(s.baseline("fake")), 30)
            r = rec(s, "fake", "a0")
            self.assertEqual((r["status"], r["first_seen"], r["last_seen"], r["chain"]), ("active", "2026-12-09", "2026-12-09", "fake"))

    def test_refresh_keeps_first_seen_and_records_period_change(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", end="2026-12-20", benefit="100円引き")]
            run_day(s, m, "2026-12-09")
            m.items = [camp("a", end="2026-12-27", benefit=None)]  # 終了日が延長され、特典は読めなくなった
            run_day(s, m, "2026-12-10")
            r = rec(s, "fake", "a")
            self.assertEqual((r["first_seen"], r["last_seen"], r["end_date"]), ("2026-12-09", "2026-12-10", "2026-12-27"))
            self.assertEqual(r["benefit"], "100円引き")  # 取れなかった項目は前の値を残す
            self.assertEqual(r["history"][-1]["from"], "2026-12-20")

    def test_unknown_keys_are_dropped(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", description="説明文テスト", image="https://example.test/x.jpg")]
            run_day(s, m, "2026-12-09")
            r = rec(s, "fake", "a")
            self.assertNotIn("description", r)
            self.assertNotIn("image", r)

    def test_validation_errors_isolate_the_chain(self):
        for bad in (camp("../x"), camp("a", title=""), camp("a", category="不明"), camp("a", end="2026/12/01"),
                    camp("a", start="2026-12-10", end="2026-12-01"), {**camp("a"), "official_url": "javascript:x"}):
            with TempStore() as s:
                m = fake_chain()
                m.items = [bad]
                st = run_day(s, m, "2026-12-09")
                self.assertIn("ValueError", st.get("error", ""), bad)
                self.assertEqual(s.load_chain("fake"), [])


class TestMovedUrl(unittest.TestCase):
    """公式が同じ施策のURLだけを付け替えたとき、1つの記録のまま続ける。"""

    def _run(self, s, mod, day, *items):
        mod.items = list(items)
        return run_day(s, mod, day)

    def _ids(self, s):
        return [r["id"] for r in s.load_chain("fake")]

    def test_moved_url_keeps_one_record(self):
        a = camp("1216-125629", start="2026-12-15", end="2026-12-28")
        b = camp("1215-125629", start="2026-12-15", end="2026-12-28")
        with TempStore() as s:
            mod = fake_chain()
            self._run(s, mod, "2026-12-17", a)
            for day in ("2026-12-18", "2026-12-19"):  # 2日目以降も aliases で同じ記録に当たる
                st = self._run(s, mod, day, b)
                self.assertEqual(st["new_campaigns"], 0)
            self.assertEqual(self._ids(s), ["1216-125629"])
            r = s.load("fake", "1216-125629")
            self.assertEqual((r["first_seen"], r["last_seen"], r["aliases"]), ("2026-12-17", "2026-12-19", ["1215-125629"]))
            self.assertTrue(r["official_url"].endswith("/1215-125629/"))
            self._run(s, mod, "2026-12-29", b)
            self.assertEqual(s.load("fake", "1216-125629")["status"], "ended")

    def test_known_has_the_new_id(self):
        seen = []
        with TempStore() as s:
            mod = fake_chain()
            self._run(s, mod, "2026-12-17", camp("a", start="2026-12-15"))
            self._run(s, mod, "2026-12-18", camp("b", start="2026-12-15"))
            plain = mod.crawl
            mod.crawl = lambda getter, today, known=None: (seen.append(set(known)), plain(getter, today))[1]
            self._run(s, mod, "2026-12-19", camp("b", start="2026-12-15"))
        self.assertEqual(seen, [{"a", "b"}])  # 詳細を毎日取り直さない

    def test_not_merged(self):
        a = camp("a", start="2026-12-15", end="2026-12-28")
        cases = {
            "期間が違う": [camp("b", start="2026-12-29", end="2027-01-11")],
            "タイトルが違う": [camp("b", title="別のクーポン配信", start="2026-12-15", end="2026-12-28")],
            "両方が一覧にある": [a, camp("b", start="2026-12-15", end="2026-12-28")],
        }
        for name, items in cases.items():
            with self.subTest(name), TempStore() as s:
                mod = fake_chain()
                self._run(s, mod, "2026-12-17", a)
                self._run(s, mod, "2026-12-18", *items)
                self.assertEqual(self._ids(s), ["a", "b"])

    def test_no_period_is_not_merged(self):
        with TempStore() as s:
            mod = fake_chain()
            self._run(s, mod, "2026-12-17", camp("a"))
            self._run(s, mod, "2026-12-18", camp("b"))
            self.assertEqual(self._ids(s), ["a", "b"])


class TestEndDate(unittest.TestCase):
    def test_ended_by_end_date_even_while_listed(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", start="2026-12-01", end="2026-12-10")]
            run_day(s, m, "2026-12-09")
            self.assertEqual(rec(s, "fake", "a")["status"], "active")
            run_day(s, m, "2026-12-10")  # 終了日の当日はまだ開催中
            self.assertEqual(rec(s, "fake", "a")["status"], "active")
            st = run_day(s, m, "2026-12-11")
            r = rec(s, "fake", "a")
            self.assertEqual((r["status"], r["ended_basis"], r["ended_on"]), ("ended", "end_date", "2026-12-10"))
            self.assertEqual(st["ended"], 1)

    def test_end_date_wins_even_when_gone_from_list(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", end="2026-12-10"), camp("b")]
            run_day(s, m, "2026-12-09")
            m.items = [camp("b")]
            run_day(s, m, "2026-12-12")
            self.assertEqual(rec(s, "fake", "a")["status"], "ended")
            self.assertEqual(rec(s, "fake", "a")["ended_basis"], "end_date")

    def test_extended_end_date_reopens(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", end="2026-12-10")]
            run_day(s, m, "2026-12-09")
            run_day(s, m, "2026-12-11")
            self.assertEqual(rec(s, "fake", "a")["status"], "ended")
            m.items = [camp("a", end="2026-12-20")]
            run_day(s, m, "2026-12-12")
            r = rec(s, "fake", "a")
            self.assertEqual((r["status"], r["end_date"]), ("active", "2026-12-20"))
            self.assertNotIn("ended_on", r)

    def test_first_seen_already_past_end_is_recorded_as_ended(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a", end="2026-12-01"), camp("b")]
            run_day(s, m, "2026-12-09")
            self.assertEqual(rec(s, "fake", "a")["status"], "ended")


class TestDisappearance(unittest.TestCase):
    def setUp(self):
        self._ctx = TempStore()
        self.s = self._ctx.__enter__()
        self.m = fake_chain()
        self.m.items = [camp("a"), camp("b")]
        run_day(self.s, self.m, "2026-12-01")

    def tearDown(self):
        self._ctx.__exit__()

    def test_two_separate_days_needed(self):
        self.m.items = [camp("b")]
        run_day(self.s, self.m, "2026-12-02")
        self.assertEqual((rec(self.s, "fake", "a")["status"], rec(self.s, "fake", "a")["missed_runs"]), ("active", 1))
        run_day(self.s, self.m, "2026-12-02")  # 同じ日の再実行は数えない
        self.assertEqual(rec(self.s, "fake", "a")["missed_runs"], 1)
        st = run_day(self.s, self.m, "2026-12-03")
        r = rec(self.s, "fake", "a")
        self.assertEqual((r["status"], r["ended_basis"], r["ended_on"]), ("ended", "disappeared", "2026-12-03"))
        self.assertEqual(st["ended"], 1)

    def test_reappearing_resets_the_count(self):
        self.m.items = [camp("b")]
        run_day(self.s, self.m, "2026-12-02")
        self.m.items = [camp("a"), camp("b")]
        run_day(self.s, self.m, "2026-12-03")
        self.assertEqual(rec(self.s, "fake", "a")["missed_runs"], 0)
        self.m.items = [camp("b")]
        run_day(self.s, self.m, "2026-12-04")
        self.assertEqual(rec(self.s, "fake", "a")["status"], "active")  # 連続ではないのでまだ終了しない

    def test_seen_and_lost_on_the_same_day_is_not_counted(self):
        self.m.items = [camp("a"), camp("b")]
        run_day(self.s, self.m, "2026-12-02")
        self.m.items = [camp("b")]
        run_day(self.s, self.m, "2026-12-02")  # 朝に見えて、同じ日の2回目で見失った
        self.assertEqual(rec(self.s, "fake", "a")["missed_runs"], 0)

    def test_ended_by_disappearance_reopens_when_listed_again(self):
        self.m.items = [camp("b")]
        run_day(self.s, self.m, "2026-12-02")
        run_day(self.s, self.m, "2026-12-03")
        self.assertEqual(rec(self.s, "fake", "a")["status"], "ended")
        self.m.items = [camp("a"), camp("b")]
        st = run_day(self.s, self.m, "2026-12-04")
        self.assertEqual(rec(self.s, "fake", "a")["status"], "active")
        self.assertEqual(st["reopened"], 1)


class TestNoJudgmentOnFailure(unittest.TestCase):
    def seed(self, s, m):
        m.items = [camp("gone"), camp("dated", end="2026-12-05"), camp("keep")]
        run_day(s, m, "2026-12-01")

    def test_exception_does_not_judge(self):
        with TempStore() as s:
            m = fake_chain()
            self.seed(s, m)
            m.error = RuntimeError("接続失敗")
            for day in ("2026-12-09", "2026-12-10", "2026-12-11"):
                st = run_day(s, m, day)
            self.assertIn("RuntimeError", st["error"])
            self.assertEqual(rec(s, "fake", "gone")["status"], "active")
            self.assertEqual(rec(s, "fake", "dated")["status"], "active")  # 終了日を過ぎていても、失敗した日は判定しない
            self.assertEqual(crawl.collect_problems({"fake": st})["errors"], ["fake"])

    def test_incomplete_list_does_not_judge_but_still_records_new(self):
        with TempStore() as s:
            m = fake_chain()
            self.seed(s, m)
            m.complete = False
            m.items = [camp("keep"), camp("fresh")]
            for day in ("2026-12-09", "2026-12-10", "2026-12-11"):
                st = run_day(s, m, day)
            self.assertFalse(st["list_ok"])
            self.assertEqual(rec(s, "fake", "gone")["status"], "active")
            self.assertEqual(rec(s, "fake", "gone").get("missed_runs", 0), 0)
            self.assertEqual(rec(s, "fake", "dated")["status"], "active")
            self.assertIsNotNone(s.load("fake", "fresh"))
            self.assertEqual(crawl.collect_problems({"fake": st})["list_failed"], ["fake"])
            # 取れた日に戻ったら、終了日は日付で判定される
            m.complete = True
            run_day(s, m, "2026-12-12")
            self.assertEqual(rec(s, "fake", "dated")["status"], "ended")

    def test_blocked_stops_without_judging(self):
        with TempStore() as s:
            m = fake_chain()
            self.seed(s, m)
            m.error = BlockedError("HTTP 403")
            st = run_day(s, m, "2026-12-09")
            self.assertTrue(st["blocked"])
            self.assertEqual(rec(s, "fake", "dated")["status"], "active")
            self.assertEqual(crawl.collect_problems({"fake": st})["blocked"], ["fake"])

    def test_empty_list_with_open_ended_items_is_suspicious(self):
        with TempStore() as s:
            m = fake_chain()
            self.seed(s, m)
            m.items = []
            st = run_day(s, m, "2026-12-09")
            self.assertTrue(st["empty_suspect"])
            self.assertFalse(st["list_ok"])
            self.assertEqual(rec(s, "fake", "gone")["status"], "active")

    def test_empty_list_is_fine_when_nothing_open_ended(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("dated", end="2026-12-20")]
            run_day(s, m, "2026-12-01")
            m.items = []
            st = run_day(s, m, "2026-12-09")
            self.assertTrue(st["list_ok"])
            self.assertEqual(rec(s, "fake", "dated")["status"], "active")

    def test_health_streak_counts_consecutive_days(self):
        with TempStore() as s:
            m = fake_chain()
            self.seed(s, m)
            m.error = RuntimeError("x")
            run_day(s, m, "2026-12-09")
            run_day(s, m, "2026-12-10")
            run_day(s, m, "2026-12-10")  # 同じ日の再実行では増えない
            self.assertEqual(crawl.load_json(s.pending_path, {})["_health"]["fake"]["days"], 2)
            m.error = None
            run_day(s, m, "2026-12-11")
            self.assertNotIn("_health", crawl.load_json(s.pending_path, {}))


class TestBurst(unittest.TestCase):
    def test_new_burst_is_held_then_resumes(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp(f"old{i}") for i in range(4)]
            run_day(s, m, "2026-12-01")
            # 1件だけ残り、5件が一度に新規 → 構造変更の疑いで保留
            m.items = [camp("old0")] + [camp(f"new{i}") for i in range(5)]
            st = run_day(s, m, "2026-12-02")
            self.assertEqual(st["new_campaigns"], 0)
            self.assertIsNone(s.load("fake", "new0"))
            self.assertFalse(st["list_ok"])
            self.assertEqual(st["suspected_restructure"]["consecutive_days"], 1)
            self.assertEqual(rec(s, "fake", "old1")["status"], "active")  # 消えて見えても終了判定しない
            self.assertEqual(rec(s, "fake", "old1")["missed_runs"], 0)
            self.assertEqual(crawl.collect_problems({"fake": st})["list_failed"], [])  # 保留は別の通知
            m.items = [camp("old0")] + [camp(f"alt{i}") for i in range(5)]  # 前日と違う集合なら保留が続く
            st = run_day(s, m, "2026-12-03")
            self.assertEqual(st["suspected_restructure"]["consecutive_days"], 2)
            # 候補が閾値以下に戻れば自然に再開
            m.items = [camp(f"old{i}") for i in range(4)] + [camp("new0")]
            st = run_day(s, m, "2026-12-04")
            self.assertEqual(st["new_campaigns"], 1)
            self.assertNotIn(crawl.BURST_KEY, crawl.load_json(s.pending_path, {})["fake"])

    def _held_day1(self, s, m):
        m.items = [camp(f"old{i}") for i in range(4)]
        run_day(s, m, "2026-12-01")
        m.items = [camp("old0")] + [camp(f"new{i}") for i in range(5)]
        st = run_day(s, m, "2026-12-02")
        self.assertEqual(st["new_campaigns"], 0)
        return st

    def test_same_candidates_on_another_day_are_accepted(self):
        with TempStore() as s:
            m = fake_chain()
            self._held_day1(s, m)
            st = run_day(s, m, "2026-12-03")  # 別の日に同じ集合 → 本当の入れ替わり
            self.assertEqual(st["new_campaigns"], 5)
            self.assertEqual(st["burst_accepted"]["held_since"], "2026-12-02")
            self.assertNotIn("suspected_restructure", st)
            self.assertIsNotNone(s.load("fake", "new0"))
            pend = crawl.load_json(s.pending_path, {})["fake"]
            self.assertNotIn(crawl.BURST_KEY, pend)
            self.assertEqual(pend[crawl.BURST_ACCEPTED_KEY][0]["date"], "2026-12-03")
            # 受け入れた日は一覧が取れた日として扱われ、消えたoldは別の日に2回で終了へ進む
            self.assertEqual(rec(s, "fake", "old1")["missed_runs"], 1)

    def test_same_day_rerun_does_not_accept(self):
        with TempStore() as s:
            m = fake_chain()
            self._held_day1(s, m)
            st = run_day(s, m, "2026-12-02")  # 同じ日の再実行
            self.assertEqual(st["new_campaigns"], 0)
            self.assertNotIn("burst_accepted", st)
            self.assertEqual(st["suspected_restructure"]["consecutive_days"], 1)
            st = run_day(s, m, "2026-12-02")
            self.assertEqual(st["new_campaigns"], 0)
            # 翌日になれば、同じ日の再実行で上書きされていない最初の集合と比べて受け入れる
            st = run_day(s, m, "2026-12-03")
            self.assertEqual(st["new_campaigns"], 5)

    def test_different_candidates_keep_holding(self):
        with TempStore() as s:
            m = fake_chain()
            self._held_day1(s, m)
            m.items = [camp("old0")] + [camp(f"other{i}") for i in range(5)]  # 毎日ちがうID: ID生成の不具合を疑う
            st = run_day(s, m, "2026-12-03")
            self.assertEqual(st["new_campaigns"], 0)
            self.assertNotIn("burst_accepted", st)
            self.assertEqual(st["suspected_restructure"]["consecutive_days"], 2)
            self.assertIsNone(s.load("fake", "other0"))

    def test_ever_changing_candidates_keep_holding_and_escalate(self):
        with TempStore() as s:
            m = fake_chain()
            self._held_day1(s, m)
            for i, day in enumerate(("2026-12-03", "2026-12-04", "2026-12-05")):
                m.items = [camp("old0")] + [camp(f"d{i}x{j}") for j in range(5)]  # 毎日まったく別の集合
                st = run_day(s, m, day)
                self.assertEqual(st["new_campaigns"], 0)
            self.assertEqual(st["suspected_restructure"]["consecutive_days"], 4)
            self.assertIsNone(s.load("fake", "d2x0"))

    def test_candidate_similarity(self):
        self.assertEqual(crawl.candidate_similarity(["a", "b"], ["b", "a"]), 1.0)
        self.assertEqual(crawl.candidate_similarity(["a", "b", "c", "d"], ["a", "b", "c", "e"]), 0.6)
        self.assertEqual(crawl.candidate_similarity([], []), 0.0)

    def test_threshold_uses_chain_override_and_small_list_rule(self):
        self.assertEqual(crawl.burst_threshold({"slug": "x"}, 5), 3)          # 小さい一覧: 7割(最低3)
        self.assertEqual(crawl.burst_threshold({"slug": "x"}, 40), 24)        # 大きい一覧: 6割
        self.assertEqual(crawl.burst_threshold({"slug": "x", "new_burst_min": 20}, 40), 24)
        self.assertEqual(crawl.burst_threshold({"slug": "x", "new_burst_min": 30}, 40), 28)

    def test_mass_disappearance_is_held(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp(f"a{i}") for i in range(6)] + [camp("stay")]
            run_day(s, m, "2026-12-01")
            m.items = [camp("stay")]  # 7件中6件が一度に消えた
            st = run_day(s, m, "2026-12-02")
            run_day(s, m, "2026-12-03")
            self.assertIn("suspected_restructure", st)
            self.assertEqual(rec(s, "fake", "a0")["status"], "active")
            self.assertEqual(rec(s, "fake", "a0").get("missed_runs", 0), 0)

    def test_sharp_drop_ratio_guard(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp(f"a{i}", end="2026-12-30") for i in range(10)]
            run_day(s, m, "2026-12-01")
            m.items = [camp("a0", end="2026-12-30")]  # 10件→1件
            st = run_day(s, m, "2026-12-02")
            self.assertFalse(st["list_ok"])
            run_day(s, m, "2026-12-03")
            st = run_day(s, m, "2026-12-04")  # 3日続いたら受け入れる
            self.assertTrue(st["list_ok"])


class TestSummary(unittest.TestCase):
    def test_run_summary_shape(self):
        with TempStore() as s:
            m = fake_chain()
            m.items = [camp("a")]
            stats = {}
            run_day(s, m, "2026-12-09", stats)
            full = {"fake": stats["fake"]}
            crawl.save_run_summary(s, full, {})
            data = crawl.load_json(s.run_summary_path, {})
            self.assertEqual(data["new"], {"fake": 1})
            for k in ("ended", "suspected", "blocked", "list_failed", "errors", "streaks"):
                self.assertIn(k, data)


if __name__ == "__main__":
    unittest.main()
