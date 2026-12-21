"""手順を細かくする直し（2026-12-21）：段の中の小さな段（detail）、答えの段の印、ヒントで値を伏せた式だけの段、
掃き出しの行の操作ごとの式、合成変換の名前と読み取った条件。数は評価用の会話と重ならないものを使う。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "core"))

import sympy as sp  # noqa: E402

from v2 import calc_tools as C  # noqa: E402
from v2.calc_flow import row_op_detail  # noqa: E402
from v2.turn import _cell, hint_count, hint_limit, hint_view_steps  # noqa: E402

A = [[3, 1], [2, -1]]
B = [[1, 4], [0, 2]]


def _val(tex: str):
    return sp.nsimplify(tex.replace("\\left(", "(").replace("\\right)", ")").replace("\\times", "*").replace("\\frac{", "(")
                        .replace("}{", ")/(").replace("}", ")"))


class ProductDetailTest(unittest.TestCase):
    def test_each_entry_has_its_sum(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": "AB, BA"}})
        ab, ba = t.steps
        self.assertTrue(ab.get("answer") and ba.get("answer"))
        R = sp.Matrix(A) * sp.Matrix(B)
        self.assertEqual(len(ab["detail"]), 4)
        for d, want in zip(ab["detail"], list(R)):
            self.assertEqual(sp.sympify(_val(d["expr"])), want)
            self.assertEqual(sp.sympify(d["value"]), want)
        self.assertIn("A の 1 行目", ab["detail"][0]["text"])
        self.assertIn("B の 1 列目", ab["detail"][0]["text"])
        self.assertIn("B の 1 行目", ba["detail"][0]["text"])  # BA は B から行を取る

    def test_hint_does_not_show_ab_but_gives_formulas(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": "AB, BA"}})
        self.assertEqual(hint_limit(t.steps), 0)  # AB の段も答え：1 段目で AB の値を出さない
        self.assertEqual(hint_count(t.steps), 1)
        view = hint_view_steps(t.steps, 1)
        self.assertEqual(len(view), 2)
        for st in view:
            self.assertTrue(st["hidden"])
            self.assertIsNone(st["after_latex"])
            self.assertEqual(st["ops"], [])
            self.assertTrue(all(d["value"] == "" and d["expr"] for d in st["detail"]))

    def test_sum_square_and_det2(self):
        M = {"A": A, "B": B}
        t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": "2A-3B"}})
        st = t.steps[-1]
        self.assertIn("同じ位置", st["label"])
        self.assertEqual([sp.sympify(d["value"]) for d in st["detail"]], list(2 * sp.Matrix(A) - 3 * sp.Matrix(B)))
        t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": "A^2"}})
        self.assertEqual([sp.sympify(d["value"]) for d in t.steps[-1]["detail"]], list(sp.Matrix(A) ** 2))
        t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": "|A|"}})
        d = t.steps[-1]["detail"][0]
        self.assertEqual(sp.sympify(d["value"]), sp.Matrix(A).det())


class PreimageTest(unittest.TestCase):
    Q = "P = [[3,1],[2,-1]]、R = [[1,4],[0,2]] で表される 1 次変換を f, g とする。点 X を f で移し、続けて g で移すと (5, 2) になった。X は？"

    def _run(self, text):
        c = C.with_names({"tool": "transform", "args": {"sequence": [], "matrix": [A, B], "preimage": [5, 2]}}, text)
        return c, C.run(c)

    def test_names_from_the_question(self):
        c, t = self._run(self.Q)
        self.assertEqual(c["args"]["names"], ["P", "R"])
        labels = " ".join(s["label"] + " ".join(s["ops"]) for s in t.steps)
        self.assertNotIn("M1", labels)
        self.assertNotIn("C =", labels)
        self.assertIn("RP", labels)
        # 読み取った条件には、問題に書かれた行列と点だけ（合成した行列 RP を出さない）
        RP = sp.Matrix(B) * sp.Matrix(A)
        self.assertNotIn(C._ml(RP), t.echo)
        self.assertIn(C._ml(sp.Matrix(A)), t.echo)
        prod = next(s for s in t.steps if s.get("detail") and "i 行目" in s["label"])
        self.assertEqual([sp.sympify(d["value"]) for d in prod["detail"]], list(RP))
        inv = next(s for s in t.steps if "逆行列" in s["label"])
        self.assertEqual(len(inv["detail"]), 3)
        self.assertEqual(sp.sympify(inv["detail"][0]["value"]), RP.det())
        self.assertTrue(t.steps[-1].get("answer"))
        X = RP.inv() * sp.Matrix([5, 2])
        self.assertIn(", ".join(C._l(v) for v in X), t.answer)

    def test_unnamed_matrices_get_names_defined_first(self):
        c, t = self._run("f の行列が (3 1 / 2 -1)、g の行列が (1 4 / 0 2)。f のあと g で移すと (5, 2)。元の点は？")
        self.assertTrue(c["args"].get("names_new"))
        self.assertIn("名前を付ける", t.steps[0]["label"])

    def test_hint_keeps_answer_hidden(self):
        _c, t = self._run(self.Q)
        lim = hint_limit(t.steps)
        self.assertEqual(lim, len(t.steps) - 1)
        last = hint_view_steps(t.steps, hint_count(t.steps))[-1]
        self.assertTrue(last["hidden"])
        self.assertTrue(all(d["value"] == "" for d in last["detail"]))


class RowOpDetailTest(unittest.TestCase):
    def test_each_row_operation(self):
        before = [["1", "2", "3"], ["4", "5", "6"]]
        after = [["1", "2", "3"], ["0", "-3", "-6"]]
        d = row_op_detail(before, ["2行 − 4×1行"], after)
        self.assertEqual(len(d), 1)
        self.assertIn("2 行目から 1 行目", d[0]["text"])
        self.assertEqual(d[0]["value"], "(0,\\ -3,\\ -6)")

    def test_mismatch_gives_nothing(self):
        before = [["1", "2", "3"], ["4", "5", "6"]]
        self.assertEqual(row_op_detail(before, ["2行 − 4×1行"], [["1", "2", "3"], ["0", "-3", "-5"]]), [])
        self.assertEqual(row_op_detail(before, ["よく分からない操作"], before), [])

    def test_system_steps_carry_row_details(self):
        t = C.run({"tool": "linear_system", "args": {"equations": ["x+2y-z=2", "2x+5y+z=9", "x+3y+3z=10"]}})
        rows = [s for s in t.steps if s.get("detail")]
        self.assertTrue(rows)
        self.assertTrue(all("（成分ごとに）" in d["text"] or "掛ける" in d["text"] or "入れかえる" in d["text"]
                            for s in rows for d in s["detail"]))


class AnswerStepTest(unittest.TestCase):
    def test_letter_system_hides_solution_column(self):
        t = C.run({"tool": "linear_system", "args": {"equations": ["kx+y=3", "x+ky=1"]}})
        at = next(i for i, s in enumerate(t.steps) if s.get("answer"))
        self.assertLess(at, len(t.steps) - 1)  # 解の段のあとに |A| = 0 の段がある
        lim = hint_limit(t.steps)
        self.assertLessEqual(lim, at)
        sol_col = _cell(r"\frac{k - 3}{k^{2} - 1}")  # y の解（(2,2) 成分を 1 にした段で先に出る）
        shown = " ".join(_cell(s.get("after_latex") or "") for s in hint_view_steps(t.steps, hint_count(t.steps)))
        self.assertNotIn(sol_col, shown)

    def test_cramer_solution_only_in_last_step(self):
        t = C.run({"tool": "linear_system", "args": {"equations": ["3x+y=7", "2x-y=3"], "method": "cramer"}})
        self.assertTrue(all("x =" not in o and "y =" not in o for s in t.steps[:-1] for o in s["ops"]))
        self.assertTrue(any("x =" in o for o in t.steps[-1]["ops"]))

    def test_cell_matches_fraction_forms(self):
        self.assertEqual(_cell(r"\frac{k - 3}{k^{2} - 1}"), _cell("(k − 3)/(k² − 1)"))
        self.assertEqual(_cell(r"\frac{4}{5}"), "4/5")


class ReviewLeakTest(unittest.TestCase):
    """2026-12-21 astra6.3 のレビュー：伏せた段の値が残る・後の段の式で伏せた値が見える・積の 1 段目に成分の値・係数の読み違い。"""

    def test_hidden_steps_send_only_text_and_formula(self):
        t = C.run({"tool": "linear_system", "args": {"equations": ["x+2y-z=2", "2x+5y+z=9", "x+3y+3z=10"]}})
        view = hint_view_steps(t.steps, hint_count(t.steps))
        hidden = [s for s in view if s.get("hidden")]
        self.assertLessEqual(len(hidden), 1)  # 見せた段のすぐ次の段だけ（その先の段の式は伏せた値を使う）
        for s in hidden:
            self.assertTrue(all(set(d) == {"text", "expr", "value"} and d["value"] == "" for d in s["detail"]))

    def test_det_of_product_does_not_show_its_formula_in_hints(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": "AB, |AB|"}})
        self.assertEqual(sum(1 for s in t.steps if s["label"].startswith("AB を計算する")), 1)  # AB を 2 度出さない
        view = hint_view_steps(t.steps, hint_count(t.steps))
        self.assertEqual([s["label"].split(" ")[0] for s in view], ["AB"])  # |AB| の式（AB の成分が入る）は出さない

    def test_detail_must_match_the_result(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": "2*3*A"}})
        st = t.steps[-1]
        self.assertTrue(not st.get("detail") or [sp.sympify(d["value"]) for d in st["detail"]] == list(6 * sp.Matrix(A)))

    def test_engine_product_has_no_entry_value_in_the_step(self):
        from calc.engine import compute_direct
        from calc.schema import ExtractedProblem

        res = compute_direct(ExtractedProblem(operation="product", matrices={"A": [["1", "4"]], "B": [["2"], ["3"]]}))
        self.assertEqual(len(res.steps), 1)
        self.assertFalse(any("14" in o for o in res.steps[0].ops))
        self.assertEqual(res.steps[0].detail[0]["value"], "14")

    def test_sum_factor_is_parenthesised(self):
        from v2.calc_flow import _nl

        k = sp.Symbol("k")
        self.assertEqual(_nl(k + 2), "\\left(k + 2\\right)")
        self.assertEqual(_nl(sp.Integer(5)), "5")


def _hint_text(tool: str, args: dict) -> tuple[str, list[dict]]:
    t = C.run({"tool": tool, "args": args})
    view = hint_view_steps(t.steps, hint_count(t.steps))
    parts = []
    for st in view:
        parts += [st.get("label") or "", " ".join(st.get("ops") or []), st.get("after_latex") or ""]
        parts += [f"{d.get('text')} {d.get('expr')} {d.get('value')}" for d in st.get("detail") or []]
    return "\n".join(parts), view


class HintAnswerRoleTest(unittest.TestCase):
    """答えの段の印（answer）：固有値・対角化・LU・グラム・シュミット・核・1 次関係・表現行列・点の像。ヒントを最後まで押しても
    答えの値が出ない（2026-12-21 のヒントの漏れの洗い出し：固有値・固有ベクトル・P などが見えていた）。"""

    def test_eigen_family_stops_before_eigenvalues(self):
        for op in ("eigen", "diagonalize", "jordan"):
            text, view = _hint_text("matrix_op", {"operation": op, "A": [[5, 2], [2, 2]]})  # 固有値 1, 6
            self.assertIn("固有多項式", text, op)
            self.assertNotIn("λ = 1", text, op)
            self.assertNotIn("(1, −2)", text, op)
            self.assertFalse(any("P をつくる" in s["label"] for s in view), op)

    def test_other_tools_do_not_show_answer_vectors(self):
        cases = [
            ("matrix_op", {"operation": "lu", "A": [[3, 1], [6, 4]]}, ["\\begin{pmatrix}3 & 1 \\\\ 0 & 2\\end{pmatrix}"]),
            ("matrix_op", {"operation": "gram_schmidt", "vectors": [[1, 0, 1], [1, 1, 0]]}, ["\\frac{1}{2}"]),
            ("kernel_image", {"A": [[1, 3, 1], [2, 6, 3]]}, ["(−3, 1, 0)"]),
            ("linear_relation", {"vectors": [[1, 0, 2], [0, 1, 1], [2, 3, 7]]}, ["(2, 3, −1)"]),
            ("linear_map", {"formula": "f(x, y) = (3x + y, x - 2y)", "point": [1, 1]}, ["(3, 1)", "(1, −2)"]),
            ("transform", {"sequence": ["scale:3", "refl_x"], "points": [[1, 2], [2, 1]]}, ["3 \\\\ -6", "6 \\\\ -3", "& -3"]),
        ]
        for tool, args, bad in cases:
            text, _view = _hint_text(tool, args)
            for b in bad:
                self.assertNotIn(b, text, (tool, b))


class ExpressionReadingTest(unittest.TestCase):
    def test_number_products_keep_their_sign(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": [[0]]}, "expr": "2*3*A"}})
        self.assertFalse(t.steps[-1].get("detail"))  # 23A と読んだ式を出さない（0 の行列でも）
        self.assertIn("2 \\times 3", t.answer)
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": "2*A-3*B"}})
        self.assertEqual([sp.sympify(d["value"]) for d in t.steps[-1]["detail"]], list(2 * sp.Matrix(A) - 3 * sp.Matrix(B)))


class DeepReviewLeakTest(unittest.TestCase):
    """2026-12-21 astra6.3 の深いレビュー：余因子・小行列式・外積・なす角・Ax = b の形・|A| = 0 の文字・点の像からの表現行列・
    折り返し・2 次曲線の行列・1 次結合の係数・文字の逆行列で、ヒントを最後まで押すと答えが見えていた。"""

    def assertHidden(self, tool, args, *values):
        text, view = _hint_text(tool, args)
        for v in values:
            self.assertNotIn(v, text, (tool, args))
        return text, view

    def test_minor_and_cofactor(self):
        A3 = [[3, 1, 2], [0, 4, 5], [1, 6, 2]]  # M12 = |0 5; 1 2| = −5、余因子 5
        self.assertHidden("minor", {"A": A3, "i": 1, "j": 2}, "= −5", "= 5")
        self.assertHidden("cofactor", {"A": A3, "i": 1, "j": 2}, "= −5", "= 5")

    def test_cofactors_show_formulas_without_values(self):
        t = C.run({"tool": "cofactors", "args": {"A": [[3, 1], [4, 6]]}})
        text, view = self.assertHidden("cofactors", {"A": [[3, 1], [4, 6]]}, "ã12 = ", "= −4")
        self.assertTrue(view and all(v.get("hidden") for v in view))  # 2 行とも、与えられた行列だけから作る式
        self.assertTrue(all(d["value"] == "" for v in view for d in v["detail"]))
        self.assertIn("(-1)^{1+2}", view[0]["detail"][1]["expr"])
        self.assertEqual(len(t.steps[0]["detail"]), 2)

    def test_cross_product_and_angle(self):
        self.assertHidden("cross_independence", {"a": [1, 0, 2], "b": [0, 1, 3]}, "(−2, −3, 1)", "= −2")
        self.assertHidden("angle_from_norms", {"norm_a": 4, "norm_b": 5, "norm_expr": "sqrt(61)", "expr": "a+b"}, "a·b = 10")

    def test_matrix_form_and_det_zero(self):
        self.assertHidden("linear_system", {"equations": ["3x+2y=5", "x-4y=6"], "operation": "matrix_form"},
                          "3 & 2 \\\\ 1 & -4")
        self.assertHidden("linear_system", {"equations": ["kx+3y=1", "3x+ky=2"], "operation": "det_zero"}, "k = −3", "k = 3")

    def test_point_images_reflection_conic_lincomb_symbolic_inverse(self):
        self.assertHidden("matrix_from_point_images", {"points": [[1, 2], [0, 1]], "images": [[2, 5], [1, 1]]},
                          "A = QP⁻¹")  # 答えの段の見出しまでは出してよいが、値は出ない（見出しは伏せた段に残る）
        t = C.run({"tool": "matrix_from_point_images", "args": {"points": [[1, 2], [0, 1]], "images": [[2, 5], [1, 1]]}})
        text, _ = _hint_text("matrix_from_point_images", {"points": [[1, 2], [0, 1]], "images": [[2, 5], [1, 1]]})
        self.assertNotIn(t.steps[-1]["after_latex"], text)
        for tool, args in (("line_reflection", {"line": "y=3x"}), ("line_reflection", {"line": "y=3x", "kind": "projection"}),
                           ("conic_equation", {"equation": "3x^2+2xy+3y^2=8", "what": "matrix"}),
                           ("linear_combination", {"vectors": [[2, 1], [1, 3]], "target": [5, 10]})):
            t = C.run({"tool": tool, "args": args})
            ans = [s for s in t.steps if s.get("answer")]
            self.assertTrue(ans, (tool, args))
            text, _ = _hint_text(tool, args)
            for s in ans:
                if "matrix" in (s.get("after_latex") or ""):  # 行列の答え（1 つの数は係数の数とたまたま重なる）
                    self.assertNotIn(s["after_latex"], text, (tool, args))
        t = C.run({"tool": "matrix_op", "args": {"operation": "inverse", "A": [["k", 1], [2, "k"]]}})
        text, _ = _hint_text("matrix_op", {"operation": "inverse", "A": [["k", 1], [2, "k"]]})
        inv = [s for s in t.steps if s.get("answer")]
        self.assertTrue(inv and inv[0]["after_latex"])
        self.assertNotIn(inv[0]["after_latex"], text)

    def test_asked_product_inside_determinant(self):
        M = {"A": [[2, 1], [0, 3]], "B": [[1, 4], [2, 1]]}  # AB = (4 9 ; 6 3)
        for expr in ("|AB|, AB", "AB, |AB|", "AB+BA, AB"):
            t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": expr}})
            self.assertEqual(sum(s["label"].startswith("AB を計算する") for s in t.steps), 1, expr)
            text, _ = _hint_text("matrix_expr", {"matrices": M, "expr": expr})
            self.assertNotIn("4 & 9", text, expr)

    def test_inline_square_names_left_and_right(self):
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {}, "expr": "[[1,2],[0,3]]^2"}})
        txt = t.steps[-1]["detail"][0]["text"]
        self.assertIn("左の行列", txt)
        self.assertIn("右の行列", txt)

    def test_inverse_formula_hides_derived_parts(self):
        from v2.turn import _formula_only
        # |A| = 1：入れかえた行列がそのまま答え。式だけを見せる段でも、行列式の値と入れかえた行列は出さない
        st = {"label": "逆行列", "detail": C._inv2_detail(sp.Matrix([[3, 5], [1, 2]]), "A")}
        view = _formula_only(st)
        text = " ".join(f"{d['text']} {d['expr']}" for d in view["detail"])
        self.assertIn("3 \\times 2", text)
        self.assertNotIn("2 & -5", text)
        self.assertNotIn("frac{1}{1}", text)
        self.assertNotIn("$1$", text)


class NumberAnswerHintTest(unittest.TestCase):
    """答えが 1 つの数（階数・行列式）のヒント：階段形の段・2 次の行列式の段の手前で止める（2026-12-21 の手元の確認：
    階数のヒントで階段形まで見え、行列式のヒントで 2 次の行列式の値まで見えていた）。"""

    def test_rank_stops_before_echelon_form(self):
        t = C.run({"tool": "matrix_op", "args": {"operation": "rank", "A": [[1, 3, 2], [2, 6, 4], [1, 2, 1]]}})
        view = hint_view_steps(t.steps, hint_count(t.steps))
        self.assertTrue(view[-1].get("hidden"))
        ech = next(s for s in t.steps if s.get("answer"))
        self.assertNotIn(ech["after_latex"], " ".join(s.get("after_latex") or "" for s in view))

    def test_det_hides_the_last_small_determinant(self):
        t = C.run({"tool": "matrix_op", "args": {"operation": "det", "A": [[3, 1, 2], [1, 4, 0], [2, 0, 5]]}})
        text, _ = _hint_text("matrix_op", {"operation": "det", "A": [[3, 1, 2], [1, 4, 0], [2, 0, 5]]})
        two = next(s for s in t.steps if s["label"].startswith("2次の行列式"))
        self.assertNotIn(" ".join(two["ops"]), text)

class EngineWordingTest(unittest.TestCase):
    def test_symbolic_pivot_is_not_called_zero(self):
        from calc._linalg import Recorder, gauss_jordan
        k = sp.Symbol("k")
        rec = Recorder()
        gauss_jordan([[k, 1, 1], [1, 2, 3]], 2, rec)
        swaps = [s.label for s in rec.steps if "入れかえる" in s.label]
        self.assertTrue(swaps)
        self.assertNotIn("0なので", swaps[0])

    def test_large_product_keeps_detail(self):
        A5 = [[(i + j) % 3 for j in range(5)] for i in range(5)]
        t = C.run({"tool": "matrix_op", "args": {"operation": "product", "A": A5, "B": A5}})
        self.assertEqual(len(t.steps[-1].get("detail") or []), 25)
        self.assertGreaterEqual(hint_count(t.steps), 1)


class FollowUpReviewTest(unittest.TestCase):
    """2026-12-21 astra6.3 の再レビュー：書き方の違う式・転置、掃き出しで解が読める段、1 次関係・基底の選び方。"""

    def test_asked_matrix_by_value(self):
        M = {"A": [[2, 1], [0, 3]], "B": [[1, 4], [2, 1]]}  # AB = (4 9 ; 6 3)、A² = (4 5 ; 0 9)、ᵗA = (2 0 ; 1 3)
        for expr, hidden in (("|AB|, A*B", "4 & 9"), ("|AB|, (AB)", "4 & 9"), ("|AA|, A^2", "4 & 5"), ("A^T B, A^T", "2 & 0")):
            text, _ = _hint_text("matrix_expr", {"matrices": M, "expr": expr})
            self.assertNotIn(hidden, text, expr)
        t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": "|AB|, |AB|"}})
        self.assertEqual(len(t.steps), 2)
        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"A": [[2, 0], [0, 3]], "B": [[4, 0], [0, 5]]}, "expr": "AB, BA"}})
        self.assertEqual(len(t.steps), 2)  # 値が同じでも、AB と BA は別の計算として残す
        self.assertTrue(all(s.get("answer") and s.get("detail") for s in t.steps))

    def test_answer_sentence_filter_reads_every_answer_step(self):
        from v2.turn import drop_answer_sentences
        M = {"A": [[2, 1], [0, 3]], "B": [[1, 4], [2, 1]]}
        t = C.run({"tool": "matrix_expr", "args": {"matrices": M, "expr": "|AB|, A*B"}})
        text = "答えは $\\begin{pmatrix}4 & 9 \\\\ 6 & 3\\end{pmatrix}$ です。積は行と列の組で計算します。"
        out, drop = drop_answer_sentences(text, t.steps)
        self.assertEqual(len(drop), 1)
        self.assertNotIn("4 & 9", out)

    def test_solve_stops_before_the_solution_shows(self):
        for args, hidden in ((({"operation": "solve", "A": [[6]], "b": [4]}), "frac{2}{3}"),
                             (({"operation": "solve", "A": [[3, 1], [1, 2]], "b": [5, 5]}), "0 & 1 & 2"),
                             (({"operation": "solve", "A": [[1, 1], [2, 2]], "b": [1, 3]}), "0 & 0 & 1")):
            text, _ = _hint_text("matrix_op", args)
            self.assertNotIn(hidden, text, args)
        for args in ({"operation": "solve", "A": [[6], [12]], "b": [4, 8]},):  # 2 行目を消す前に x = 2/3 が出ていた
            text, _ = _hint_text("matrix_op", args)
            self.assertNotIn("1 & \\frac{2}{3}", text, args)
        text, _ = _hint_text("linear_system", {"equations": ["x+y+2z=3", "y+3z=1"]})  # x = 2 + z
        self.assertNotIn("1 & 0 & -1 & 2", text)

    def test_relation_and_basis_choice(self):
        text, _ = _hint_text("linear_relation", {"vectors": [[1, 3], [2, 1], [4, 7]]})  # rref (1 0 2 ; 0 1 1)
        self.assertNotIn("1 & 0 & 2", text)
        text, _ = _hint_text("span_basis", {"vectors": [[1, 0, 2], [2, 1, 3], [0, 1, -1]]})
        self.assertNotIn("番目", text)

    def test_symbolic_wording(self):
        t = C.run({"tool": "matrix_op", "args": {"operation": "inverse", "A": [["p", 2], ["q", 5]]}})
        self.assertIn("\\neq 0", t.answer)
        t = C.run({"tool": "matrix_op", "args": {"operation": "rank", "A": [["c^2+4", 2], [1, 3]]}})
        self.assertNotIn("0 になることもある", " ".join(s["label"] for s in t.steps))


if __name__ == "__main__":
    unittest.main()
