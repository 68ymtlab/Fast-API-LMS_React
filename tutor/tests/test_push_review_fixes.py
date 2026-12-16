"""PR #134 の追加分を push する前のレビュー（Codex・Opus）で見つかった問題の直し。

- 操作を選ぶ待ちのときに、入力欄で付けた新しい行列と操作を送ると、新しい行列を無視して前の行列で計算した
- 「〜に移る点」の決まりが、座標だけで計算を選び、別の行列の計算や「求めた変換をしていない」とした計算を答えにした
- 教科書のページの題に \\ があると「このページ」で re.error、「この行列」を「この行」と読んで行を選ばせた
- 振り返りで、読み込んだ記録の上限を総数のように言い、DB を使わない設定では「まだ質問がありません」と言った
- 監査した設定の確かめが、実装と違う読み方（空白を落とす・空を既定とみなす）をしていた
- 生きている知らせの間隔が空だと起動できず、0 だと送り続けた
- 読み取りの確認の途中に行列だけを送って直すと、求める操作が消えて聞き返した（Opus）
- 文字を含む正方でない行列の逆像を「無い」と言い切った、合成の変換の問いに行列だけの計算を当てた（Opus）
（検索の絞り込みの直しは test_rerank_prefilter.py）
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "core"), str(ROOT / "app")]

import verified_config as VC  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402
from v2 import plan as PL  # noqa: E402
from v2 import turn as T  # noqa: E402


class PendingMatrixTests(unittest.TestCase):
    def test_new_matrix_in_text_is_used_instead_of_the_pending_one(self):
        state = {"pending": {"type": "choose_operation", "matrix": [["1", "0"], ["0", "1"]], "name": "A"}}
        resp, _ = T.handle_turn(state, {"text": "A = [[2,0],[0,2]]、行列式"}, deps(FakeLLM()))
        text = resp.get("text_md") or ""
        self.assertIn("4", text)
        self.assertNotIn("= 1", text)

    def test_operation_alone_still_uses_the_pending_matrix(self):
        state = {"pending": {"type": "choose_operation", "matrix": [["2", "0"], ["0", "3"]], "name": "A"}}
        resp, _ = T.handle_turn(state, {"text": "行列式"}, deps(FakeLLM()))
        self.assertIn("6", resp.get("text_md") or "")


class PreimageRuleAmbiguityTests(unittest.TestCase):
    class _Judge:
        def __init__(self, checks):
            self.checks = checks

        def json(self, *a, **k):
            return {"checks": self.checks}

    @staticmethod
    def calc(matrix):
        from v2 import calc_tools as CTL
        c = {"tool": "transform", "args": {"sequence": [], "point": None, "points": None, "matrix": matrix, "preimage": [2, 3, 5]}}
        return {**c, "result": CTL.run(c), "point_as_preimage": True}

    def test_two_calcs_with_the_same_point_are_not_guessed(self):
        ask = "B = [[2,0],[0,3],[2,3]] の表す 1 次変換で (2,3,5) に移る点"
        done = [self.calc([[1, 0], [0, 1], [1, 1]]), self.calc([[2, 0], [0, 3], [2, 3]])]
        judge = self._Judge([{"asked": ask, "calc": 0, "skipped": False, "same": False, "part": False}])
        self.assertEqual(PL.match(judge, ask, [{"text": ask, "kind": "compute"}], done)["answers"], [0])

    def test_a_calc_judged_skipped_is_not_used(self):
        ask = "A = [[1,0],[0,1],[1,1]] で (2,3,5) に移る点"
        judge = self._Judge([{"asked": ask, "calc": 1, "skipped": True, "same": False, "part": False}])
        out = PL.match(judge, ask, [{"text": ask, "kind": "compute"}], [self.calc([[1, 0], [0, 1], [1, 1]])])
        self.assertEqual(out["answers"], [0])


class PageReferenceTests(unittest.TestCase):
    def ref(self, q, title):
        import v2_adapter as V
        return V.page_reference(q, {"title": title}, first_turn=True)

    def test_backslash_in_the_title(self):
        self.assertEqual(self.ref("このページの要点は？", r"$\mathbb{R}^n$ の部分空間"),
                         (r"教科書の「$\mathbb{R}^n$ の部分空間」の要点は？", None))

    def test_this_matrix_is_not_this_row(self):
        self.assertEqual(self.ref("この行列の意味は？", "2.1 行列"), ("この行列の意味は？", None))
        self.assertIn("選んで", self.ref("この行はなぜ消えるの？", "2.2 掃き出し法")[1])


class SummaryTests(unittest.TestCase):
    def test_current_without_saved_turns_uses_the_state(self):
        import v2_adapter as V
        s = V.V2Session()
        s.v2_state = {"turn": 3, "gaps": []}
        self.assertIn("この会話では 3 回", s.summarize_weak_points(turns=[], scope="current"))

    def test_truncated_counts_say_recent(self):
        import v2_adapter as V
        turns = [{"role": "student", "text": "Q"}, {"role": "tutor", "knowledge_mode": "textbook"}]
        out = V.V2Session().summarize_weak_points(turns=turns, scope="all", truncated=True)
        self.assertIn("直近の記録で 1 回", out)


class VerifiedConfigReadingTests(unittest.TestCase):
    OK = {"TUTOR_FLOW": "qa", "TUTOR_THINK_ANSWER": "all", "TUTOR_REASONING_EFFORT": "low"}

    def test_reads_like_the_implementation(self):
        model = VC.VERIFIED_MODEL
        self.assertEqual(VC.differences(model, {**self.OK, "TUTOR_UNITS_FILE": __file__}), [])
        self.assertEqual(VC.differences(model, {**self.OK, "TUTOR_FLOW": " QA ", "TUTOR_UNITS_FILE": __file__}), [])
        for bad in ({"TUTOR_THINK_ANSWER": " all"}, {"TUTOR_THINK_ANSWER": "ALL"}, {"TUTOR_V2_RETRIEVER": ""}):
            with self.subTest(bad):
                self.assertTrue(VC.differences(model, {**self.OK, **bad, "TUTOR_UNITS_FILE": __file__}))


class PingTests(unittest.TestCase):
    def test_bad_values(self):
        import main as M
        for raw, want in (("", 15.0), ("abc", 15.0), ("0", 1.0), ("5", 5.0)):
            with self.subTest(raw), mock.patch.dict(os.environ, {"TUTOR_STREAM_PING_SEC": raw}):
                self.assertEqual(M._ping_sec(), want)


class ConfirmMatrixFixTests(unittest.TestCase):
    def test_matrix_only_text_corrects_the_matrix_and_keeps_the_operation(self):
        from v2 import calc_flow as CF
        self.assertEqual(CF.only_matrix("A = [[2,1],[1,1]]、"), {"name": "A", "rows": [["2", "1"], ["1", "1"]], "operation": None})
        self.assertIsNone(CF.only_matrix("A = [[2,1],[1,1]]、行列式"))
        state = {"pending": {"type": "confirm_matrix", "operation": "inverse",
                             "problem": {"operation": "inverse", "matrices": {"A": [["1", "2"], ["3", "4"]]}}}}
        with mock.patch.object(T, "_route_text", side_effect=AssertionError("new question")):
            resp, _ = T.handle_turn(state, {"text": "A = [[2,1],[1,1]]、"}, deps(FakeLLM()))
        self.assertIn("-1", resp.get("text_md") or "")  # [[2,1],[1,1]] の逆行列 [[1,-1],[-1,2]]


class GridIntoTextGuardTests(unittest.TestCase):
    def test_guards(self):
        from v2 import calc_flow as CF
        m = {"name": "A", "rows": [["1", "0"], ["0", "1"], ["1", "1"]], "operation": None}
        self.assertIsNone(CF.grid_into_text(m, "A = [[1,2],[3,4]] で (2,3,5) に移る点は？"))   # 文にもう行列がある
        self.assertIsNone(CF.grid_into_text({**m, "rows": [["1", "0"], ["1"]]}, "A で (2,3) に移る点は？"))  # 行の長さ
        self.assertIsNone(CF.grid_into_text({**m, "name": "AB"}, "AB で (2,3,5) に移る点は？"))
        self.assertEqual(CF.grid_into_text({**m, "rows": [[None, "1"], ["1", "1"]]}, "A で (2,3) に移る点は？"),
                         "A = [[0,1],[1,1]] とする。A で (2,3) に移る点は？")


class MorePreimageTests(unittest.TestCase):
    def test_composite_moves_are_not_matched_to_a_matrix_only_calc(self):
        ask = "A = [[1,0],[0,1],[1,1]] で移したあと回転して (2,3,5) に移る点"
        judge = PreimageRuleAmbiguityTests._Judge([{"asked": ask, "calc": 0, "skipped": False, "same": False, "part": False}])
        done = [PreimageRuleAmbiguityTests.calc([[1, 0], [0, 1], [1, 1]])]
        self.assertEqual(PL.match(judge, ask, [{"text": ask, "kind": "compute"}], done)["answers"], [0])

    def test_symbolic_rectangular_preimage_is_not_decided(self):
        from v2 import calc_tools as CTL
        c = {"tool": "transform", "args": {"sequence": [], "point": None, "points": None,
                                           "matrix": [["a", 0], [0, 1], [1, 1]], "preimage": [2, 3, 5]}}
        with self.assertRaises(Exception):
            CTL.run(c)


class MorePageReferenceTests(unittest.TestCase):
    def test_subspace_and_kokode_iu(self):
        import v2_adapter as V
        for q in ("その部分空間の次元は？", "ここでいう基底って何？"):
            with self.subTest(q):
                self.assertEqual(V.page_reference(q, {"title": "A.1"}, first_turn=True), (q, None))


class PrefilterAuditedSettingTests(unittest.TestCase):
    def test_prefilter_zero_differs_from_the_audit(self):
        ok = {"TUTOR_FLOW": "qa", "TUTOR_THINK_ANSWER": "all", "TUTOR_REASONING_EFFORT": "low", "TUTOR_UNITS_FILE": __file__}
        self.assertEqual(VC.differences(VC.VERIFIED_MODEL, {**ok, "TUTOR_RERANK_PREFILTER": "100"}), [])
        self.assertTrue(VC.differences(VC.VERIFIED_MODEL, {**ok, "TUTOR_RERANK_PREFILTER": "0"}))


if __name__ == "__main__":
    unittest.main()
