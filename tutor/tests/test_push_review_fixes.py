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

    def test_empty_value_is_shown_as_empty_not_as_the_default(self):
        model = VC.VERIFIED_MODEL
        empty = VC.differences(model, {**self.OK, "TUTOR_THINK_ANSWER": "", "TUTOR_UNITS_FILE": __file__})
        self.assertEqual(empty, ["TUTOR_THINK_ANSWER=（空）（監査したときは all）"])
        unset = {k: v for k, v in self.OK.items() if k != "TUTOR_THINK_ANSWER"}
        self.assertEqual(VC.differences(model, {**unset, "TUTOR_UNITS_FILE": __file__}),
                         ["TUTOR_THINK_ANSWER=nonfull（監査したときは all）"])
        self.assertEqual(VC.differences(model, {**self.OK, "TUTOR_FLOW": "  ", "TUTOR_UNITS_FILE": __file__}),
                         ["TUTOR_FLOW=（空白）（監査したときは qa）"])
        self.assertIn("TUTOR_V2_RETRIEVER=（空）（監査したときは units）",
                      VC.differences(model, {**self.OK, "TUTOR_V2_RETRIEVER": "", "TUTOR_UNITS_FILE": __file__}))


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

    def test_matrix_only_text_does_not_rebuild_a_problem_with_several_parts(self):
        # A と b に分かれた連立方程式などを行列 1 つで作り直すと右辺などが消えるので、新しい質問として扱う
        A = [["1", "2"], ["3", "4"]]
        cases = [("solve", {"matrices": {"A": [["1", "1"], ["1", "-1"]], "b": [["3"], ["1"]]}}),
                 ("det", {"matrices": {"A": A}, "vectors": {"v": ["1", "2"]}}),
                 ("power", {"matrices": {"A": A}, "params": {"n": "3"}}),
                 ("independence", {"matrices": {"vectors": [["1", "0", "1"], ["0", "1", "1"]]}})]
        for op, prob in cases:
            state = {"pending": {"type": "confirm_matrix", "operation": op, "problem": {"operation": op, **prob}}}
            with self.subTest(prob), mock.patch.object(T.CF, "from_grid", side_effect=AssertionError("rebuilt")), \
                    mock.patch.object(T, "_route_text", return_value={"kind": "answer", "text_md": "new"}) as route:
                resp, _ = T.handle_turn(state, {"text": "A = [[2,1],[1,1]]、"}, deps(FakeLLM()))
            self.assertTrue(route.called)
            self.assertEqual(resp.get("text_md"), "new")

    def test_method_hint_is_kept_when_the_matrix_is_corrected(self):
        state = {"pending": {"type": "confirm_matrix", "operation": "det",
                             "problem": {"operation": "det", "matrices": {"A": [["1", "2"], ["3", "4"]]}, "method_hint": "cofactor"}}}
        seen = {}
        real = T.CF.from_problem

        def spy(ctx, p, *a, **k):
            seen["p"] = p
            return real(ctx, p, *a, **k)
        with mock.patch.object(T.CF, "from_problem", side_effect=spy), \
                mock.patch.object(T, "_route_text", side_effect=AssertionError("new question")):
            T.handle_turn(state, {"text": "A = [[2,1],[1,1]]、"}, deps(FakeLLM()))
        self.assertEqual((seen["p"].method_hint, seen["p"].matrices), ("cofactor", {"A": [["2", "1"], ["1", "1"]]}))
        # 操作が変わったら（入力欄で別の操作を選んだ）、前の操作の方法は引き継がない
        with mock.patch.object(T.CF, "from_problem", side_effect=lambda ctx, p, *a, **k: seen.update(p=p)):
            T.CF.from_grid(mock.MagicMock(state=state, debug={}), {"name": "A", "rows": [["2", "1"], ["1", "1"]], "operation": "inverse"}, "")
        self.assertIsNone(seen["p"].method_hint)


class OfftopicRescuePairTests(unittest.TestCase):
    class PairSearcher:
        """例題（点が低い）と解答（点が高い）の組を返す。top_k で切る（本物の検索と同じ）。"""
        def search(self, query, top_k=None, generate_answer=False, **kw):
            pair = [{"entity_id": "ex", "type": "例題", "section": "1.1", "content": "例題", "rerank_score": 0.3},
                    {"entity_id": "sol", "type": "解答", "section": "1.1", "content": "解答", "rerank_score": 0.8}]
            return {"results": pair[:top_k or 5], "context": ""}

    def test_solution_score_of_the_pair_is_seen(self):
        from test_v2_turn import classify_json
        llm = FakeLLM(classify=classify_json(is_linear_algebra=False, goal="reason"))
        resp, _ = T.handle_turn({}, {"text": "a+b=b+a ってなんで成り立つの？"}, deps(llm, self.PairSearcher()))
        self.assertEqual(resp["debug"].get("offtopic_rescued"), 0.8)

class GridIntoTextGuardTests(unittest.TestCase):
    def test_guards(self):
        from v2 import calc_flow as CF
        m = {"name": "A", "rows": [["1", "0"], ["0", "1"], ["1", "1"]], "operation": None}
        self.assertIsNone(CF.grid_into_text(m, "A = [[1,2],[3,4]] で (2,3,5) に移る点は？"))   # 文に同じ名前の行列がある
        self.assertIsNone(CF.grid_into_text(m, "[[1,2],[3,4]] で (2,3,5) に移る点は？"))       # 名前の無い行列は A
        self.assertEqual(CF.grid_into_text({**m, "name": "B"}, "A = [[1,2],[3,4]] として AB は？"),
                         "B = [[1,0],[0,1],[1,1]] とする。A = [[1,2],[3,4]] として AB は？")  # 別の名前なら書き込む
        self.assertEqual(CF.grid_into_text({**m, "name": "B"}, "B で \\begin{pmatrix}2\\\\3\\\\5\\end{pmatrix} に移る点は？"),
                         "B = [[1,0],[0,1],[1,1]] とする。B で \\begin{pmatrix}2\\\\3\\\\5\\end{pmatrix} に移る点は？")  # 点（1 列）は止めない
        for text in ("Bを[[1,2],[3,4]]として AB は？", "B:[[1,2],[3,4]] として AB は？"):  # 名前を読めない書き方の B
            with self.subTest(text):
                self.assertIsNone(CF.grid_into_text({**m, "name": "B"}, text))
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

    M = "A = [[1,0],[0,1],[1,1]]"

    def test_other_moves_are_not_plainly_one_move(self):
        # 2 回以上の変換・迷う書き方では使わない（取りこぼすと、合成の問いに行列 1 つの計算を確かめた答えとして当てる）
        M = self.M
        for ask in (f"{M} で移したあと B で移すと (2,3,5) になる点", f"{M} で移し、続けて B で移すと (2,3,5) になる点",
                    f"{M} で移してさらに回転すると (2,3,5) になる点", f"{M} で移したあと [[0,-1,0],[1,0,0],[0,0,1]] で移すと (2,3,5) になる点",
                    "f で移し、続けて g で移すと (2,3,5) になる点", f"{M} で移したあと 90° 回すと (2,3,5) になる点",
                    "Ａで移したあとＢで移すと (2,3,5) になる点", "A_1 で移し A_2 で移すと (2,3,5) になる点", f"{M} で移して 2 倍すると (2,3,5) になる点",
                    "g∘f で (2,3,5) に移る点", "f に続いて g を施すと (2,3,5) になる点", "f のあと g を行うと (2,3,5) になる点",
                    "BA で (2,3,5) に移る点", "A で 2 回移すと (2,3,5) になる点", "A で移したのち B で移すと (2,3,5) になる点",
                    # P・Q は行列の名前にもよく使う（点の名前として外すと、2 つ目の行列を見落とした：Opus のレビュー）
                    f"{M} で移した点を P で移すと (2,3,5) になる点", f"{M} で移した点を直交行列 Q で移すと (2,3,5) になる点",
                    f"P で移して {M} で移すと (2,3,5) になる点",
                    f"{M} で移した点を z 軸のまわりに 90° まわすと (2,3,5) に移る点",
                    f"{M} で移した点の x 座標と y 座標を入れ替えると (2,3,5) になる元の点",
                    f"{M} で移した点に (1,1,1) を足すと (2,3,5) になる点", "A₁ で移し A₂ で移すと (2,3,5) になる点",
                    f"{M} で移し、ψ で移すと (2,3,5) になる点", f"{M} で移し、f で移すと (2,3,5) になる点",
                    "2 つの変換で (2,3,5) に移る点", "最終的に (2,3,5) に移る点",
                    # 「移す」が 2 回（名前の数え方に頼らない）、添字つきの f、積の書き方（Bx）、太字の名前（Opus のレビュー）
                    f"{M} で移した点を線形写像 g で移すと (2,3,5) になる点", "1 次変換 f で移した点を 1 次変換 g で移すと (2,3,5) になる点",
                    f"{M} で移した点を 1 次変換 T で移すと (2,3,5) になる点", "変換 A で移した点を変換 B で移すと (2,3,5) になる点",
                    "f_1 で移し、f_2 で移すと (2,3,5) になる点", "f₁ で移し f₂ で移すと (2,3,5) になる点", "f で移し、f' で移すと (2,3,5) になる点",
                    f"Bx を {M} で移すと (2,3,5) になる元の点 x", "A(Bx) が (2,3,5) に移る点",
                    "$\\mathbf{A}$ で移し、$\\mathbf{B}$ で移すと (2,3,5) になる点", f"{M} で移した点を投影すると (2,3,5) になる点",
                    f"{M} で移した点を x 軸方向に 1 だけ移動すると (2,3,5) になる点", "2 つの 1 次変換で順に移すと (2,3,5) になる点",
                    f"{M} で移し、φ によって移すと (2,3,5) になる点"):
            with self.subTest(ask):
                self.assertFalse(PL._plainly_one_move(ask))

    def test_one_move_wording_is_plainly_one_move(self):
        # 変換 1 回の言い方（使わないと、この決まりを入れた元の誤り（別の量と判定）に戻る：Opus の再レビュー）
        M = self.M
        for ask in (f"{M} で移した後の点が (2,3,5) になる元の点を求めよ", f"{M} による変換後の点が (2,3,5) となる元の点",
                    f"次に、{M} で (2,3,5) に移る点を求めよ", f"さらに、{M} で (2,3,5) に移る点を求めよ",
                    f"{M} で点 P が (2,3,5) に移るとき P を求めよ", f"{M} の表す1次変換 T で (2,3,5) に移る点",
                    f"R^2 の点で、{M} により (2,3,5) に移る点", f"\\mathbb{{R}}^2 の点で {M} で (2,3,5) に移る点",
                    f"{M}, A^T で (2,3,5) に移る点", "Ａ＝[[1,0],[0,1],[1,1]] で (2,3,5) に移る点",
                    "A：[[1,0],[0,1],[1,1]] とする。A で (2,3,5) に移る点", "行列 [[1,0],[0,1],[1,1]] を A とする。A で (2,3,5) に移る点",
                    "A_1 = [[1,0],[0,1],[1,1]] とし、A_1 で (2,3,5) に移る点", f"{M} の表す 1 次変換で (2,3,5) に移る点は？",
                    f"{M} の表す 1 次変換を f とするとき、f によって (2,3,5) に移る点",
                    f"{M} の表す 1 次変換を T とするとき、T によって (2,3,5) に移る点",
                    f"{M} で \\begin{{pmatrix}}2\\\\3\\\\5\\end{{pmatrix}} に移る点", f"{M} で点 P(x, y) が Q(2,3,5) に移るとき P を求めよ",
                    f"{M} の表す R2 から R3 への1次変換で (2,3,5) に移る点", f"{M} で点 P_1 が (2,3,5) に移るとき P_1 を求めよ",
                    f"{M} の表す1次変換 T_1 で (2,3,5) に移る点", f"{M} で (2,3,5) に移る点を求めよ。最終的な答えだけでいい"):
            with self.subTest(ask):
                self.assertTrue(PL._plainly_one_move(ask))

    def _match(self, ask, calc_matrix):
        judge = PreimageRuleAmbiguityTests._Judge([{"asked": ask, "calc": 0, "skipped": False, "same": False, "part": False}])
        return PL.match(judge, ask, [{"text": ask, "kind": "compute"}], [PreimageRuleAmbiguityTests.calc(calc_matrix)])["answers"]

    def test_rule_through_match(self):
        A = [[1, 0], [0, 1], [1, 1]]
        self.assertEqual(self._match(f"{self.M} の表す1次変換 T で (2,3,5) に移る点", A), [1])  # 1 次変換の名前 T は 2 つ目の行列ではない
        self.assertEqual(self._match("f で移し、続けて g で移すと (2,3,5) になる点", A), [0])   # 行列 1 つの計算は合成の答えにしない
        self.assertEqual(self._match(f"さらに、{self.M} で (2,3,5) に移る点を求めよ", A), [1])     # 文の頭のつなぎの言葉
        self.assertEqual(self._match("A：[[1,0],[0,1],[1,1]] とする。A で (2,3,5) に移る点", A), [1])  # 名前を読めない書き方の同じ A
        self.assertEqual(self._match("g∘f で (2,3,5) に移る点", A), [0])

    def test_rule_needs_a_single_matrix_calc_and_looks_at_the_whole_question(self):
        A = [[1, 0], [0, 1], [1, 1]]
        ask = f"{self.M} で (2,3,5) に移る点"
        for args in ({"matrix": [A, [[0, -1, 0], [1, 0, 0], [0, 0, 1]]], "sequence": []},   # 行列を並べた合成の計算
                     {"matrix": A, "sequence": ["rotate_z_90"]}):                           # 変換の列がある計算
            with self.subTest(args):
                d = {"tool": "transform", "args": {"point": None, "points": None, "preimage": [2, 3, 5], **args},
                     "result": PreimageRuleAmbiguityTests.calc(A)["result"], "point_as_preimage": True}  # 結果の形だけ借りる
                judge = PreimageRuleAmbiguityTests._Judge([{"asked": ask, "calc": 0, "skipped": False, "same": False, "part": False}])
                self.assertEqual(PL.match(judge, ask, [{"text": ask, "kind": "compute"}], [d])["answers"], [0])
        # 計画が短く言い直した問いに 2 つ目の変換が無くても、質問の全文にあれば使わない
        question = f"f は {self.M} の表す変換、g は z 軸のまわりの回転。f のあと g で移すと (2,3,5) になる点は？"
        short = "(2,3,5) に移る点"
        judge = PreimageRuleAmbiguityTests._Judge([{"asked": short, "calc": 0, "skipped": False, "same": False, "part": False}])
        done = [PreimageRuleAmbiguityTests.calc(A)]
        self.assertEqual(PL.match(judge, question, [{"text": short, "kind": "compute"}], done)["answers"], [0])
        # 合成の計算（行列を並べたもの）には使わない（判定まかせ。数を比べると順の違いなどを見落とす）
        self.assertEqual(self._match(f"{self.M} で移したあと [[0,-1,0],[1,0,0],[0,0,1]] で移すと (2,3,5) になる点",
                                     [A, [[0, -1, 0], [1, 0, 0], [0, 0, 1]]]), [0])

    def test_one_move_wording_still_uses_the_preimage_rule(self):
        ask = "A = [[1,0],[0,1],[1,1]] で移した後の点が (2,3,5) になる元の点を求めよ"
        judge = PreimageRuleAmbiguityTests._Judge([{"asked": ask, "calc": 0, "skipped": False, "same": False, "part": False}])
        done = [PreimageRuleAmbiguityTests.calc([[1, 0], [0, 1], [1, 1]])]
        self.assertEqual(PL.match(judge, ask, [{"text": ask, "kind": "compute"}], done)["answers"], [1])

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
