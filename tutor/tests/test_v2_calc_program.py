"""式で計算する道具（calc_program）：安全な実行・入力の数の確かめ・2 回の一致・表示。偽の LLM だけを使う（ネットワークなし）。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import sympy as sp  # noqa: E402

from v2 import calc_program as C  # noqa: E402
from v2 import calc_tools as CTL  # noqa: E402

Q = "A=[[2,−1],[1,3]] のとき A²−5A+7E を計算して"


def prog(*steps, answer=None, quantity="A²−5A+7E"):
    st = [{"label": lb, "name": n, "expr": e} for lb, n, e in steps]
    return {"quantity": quantity, "steps": st, "answer": answer or st[-1]["name"]}


P1 = prog(("行列 A", "A", "Matrix([[2, -1], [1, 3]])"), ("A² を計算する", "A2", "A**2"), ("A² − 5A + 7E", "R", "A2 - 5*A + 7*eye(2)"))
P2 = prog(("行列 A", "A", "Matrix([[2, -1], [1, 3]])"), ("まとめて計算する", "R", "A*A - 5*A + 7*eye(2)"))
WRONG = prog(("行列 A", "A", "Matrix([[2, -1], [1, 3]])"), ("A² だけ", "R", "A**2"))


class FakeLLM:
    """1 回目・2 回目の書き出しを決めて返す（task 名 calc_program_1 / _2 で見分ける）。"""

    def __init__(self, first, second):
        self.out = {"calc_program_1": first, "calc_program_2": second}
        self.calls = []

    def json(self, task, system, user, **kw):
        self.calls.append((task, kw.get("temperature")))
        return self.out[task]


def rejected(expr, question=Q, name="R"):
    try:
        C.check_program(prog(("x", name, expr)), question)
    except C.ProgramError as exc:
        return str(exc)
    return None


class SafetyTests(unittest.TestCase):
    def test_hostile_inputs_are_rejected_before_running(self):
        hostile = [
            "__import__('os').system('ls')",
            "open('/etc/passwd')",
            "eval('1+1')",
            "().__class__.__bases__[0].__subclasses__()",
            "Matrix([[1]]).det.__globals__",
            "x.subs.__self__",
            "Matrix('os.system(1)')",              # sympify は文字列を eval する
            "x.subs('__import__(\"os\")', 1)",
            "Symbol('a; import os')",
            "(lambda: 1)()",
            "[i for i in Matrix([1, 2])]",
            "solve(x - 1, x, dict=True)",          # キーワード引数
            "getattr(x, 'subs')",
            "1 if x else 2",
            "1 < x < 2",                           # 比較は 1 つだけ（sympy の関係に直す）
            "x is None",
            "2**10**10",                           # 数の爆発
            "x**100000",
        ]
        for e in hostile:
            with self.subTest(e=e):
                self.assertIsNotNone(rejected(e))

    def test_bad_names_and_shapes(self):
        self.assertIsNotNone(rejected("1", name="__class__"))
        self.assertIsNotNone(rejected("1", name="pi"))        # 定数は上書きしない
        self.assertIsNotNone(rejected("1", name="a, __b"))
        self.assertIsNotNone(rejected("undefined_name + 1"))
        with self.assertRaises(C.ProgramError):
            C.check_program({"quantity": "q", "steps": [], "answer": "R"}, Q)
        with self.assertRaises(C.ProgramError):
            C.check_program(prog(("a", "R", "A**2")), Q)     # 前の行に無い名前
        with self.assertRaises(C.ProgramError):
            C.check_program({**P1, "answer": "nothing"}, Q)

    def test_floats_are_rejected_exact_forms_are_kept(self):
        q = "原点のまわりに 45° 回転したら点 (√2, 3√2) に移った"
        self.assertIn("float", rejected("Matrix([1.414, 4.243])", q))
        self.assertIsNone(rejected("Matrix([sqrt(2), 3*sqrt(2)])", q))
        self.assertIsNone(rejected("rad(45)", q))
        # 1/2 は 0.5 ではなく有理数として計算する
        r = C._run_one(prog(("半分", "h", "1/2")), "1/2 を")
        self.assertEqual(r["final"], sp.Rational(1, 2))

    def test_runaway_sympy_call_is_stopped(self):
        p = prog(("重い計算", "R", "factor(expand((x + y + z + t + s + k)**12))"))
        q = "12"
        C.check_program(p, q)
        t0 = time.monotonic()
        res = C.execute([p], q, timeout=1.0)
        self.assertEqual(res.get("error"), "timeout")
        self.assertLess(time.monotonic() - t0, 5.0)

    def test_list_repetition_and_huge_matrices_fail_in_the_child(self):
        for e in ("[0, 1] * 1000", "eye(1000)"):
            p = prog(("x", "R", e))
            res = C.execute([p], "1000")
            self.assertFalse(res["runs"][0]["ok"], e)


class ForgivingSyntaxTests(unittest.TestCase):
    """1 回目の測定で、正しい計算が書き方だけで捨てられていた形（関数名と同じ名前・タプルの分け受け・sympy の戻り値の形）。"""

    def run_prog(self, q, *steps):
        p = prog(*steps)
        C.check_program(p, q)
        return C._run_one(p, q)

    def test_names_unpacking_and_function_names(self):
        r = self.run_prog("[[4,−2],[1,1]] を対角化", ("A", "A", "Matrix([[4, -2], [1, 1]])"), ("対角化", "P, D", "diagonalize(A)"),
                          ("D の確かめ", "cross", "inverse(P) * A * P"), ("比べる", "R", "(D, cross == D)"))
        self.assertEqual(r["final"][0], sp.diag(2, 3))
        self.assertIs(r["final"][1], sp.true)

    def test_eigenvectors_rref_linsolve_shapes(self):
        r = self.run_prog("[[2,3],[1,4]]", ("A", "A", "Matrix([[2, 3], [1, 4]])"), ("固有", "E", "eigenvectors(A)"),
                          ("最初の固有ベクトル", "v", "E[0][1][0]"))
        self.assertEqual(list(r["final"]), [-3, 1])
        r = self.run_prog("[[2,1],[1,1]] で (4,1)", ("A", "A", "Matrix([[2, 1], [1, 1]])"), ("右辺", "b", "Matrix([4, 1])"),
                          ("解く", "S", "linsolve(A, b)"))
        self.assertEqual(r["final"], sp.FiniteSet((3, -2)))
        r = self.run_prog("[[1,2],[2,4]]", ("A", "A", "Matrix([[1, 2], [2, 4]])"), ("簡約化", "R, piv", "rref(A)"), ("主成分", "ans", "piv"))
        self.assertEqual(tuple(r["final"]), (0,))
        r = self.run_prog("[[1,2],[3,4]]", ("A", "A", "Matrix([[1, 2], [3, 4]])"), ("並べる", "H", "hstack([A.col(0), A.col(1)])"),
                          ("余因子行列", "Cm", "cofactor_matrix(H)"), ("確かめ", "R", "adjugate(A) - transpose(Cm)"))
        self.assertTrue(r["final"].is_zero_matrix)

    def test_lowercase_letters_become_symbols(self):
        r = self.run_prog("[[a,b],[c,d]] の固有方程式", ("A", "A", "Matrix([[a, b], [c, d]])"), ("固有多項式", "f", "det(A - lam*eye(2))"))
        self.assertEqual(sp.expand(r["final"]).coeff(C.SYMS["lam"], 1), -(C.SYMS["a"] + sp.Symbol("d", real=True)))


class NumbersTests(unittest.TestCase):
    def test_numbers_must_come_from_the_question(self):
        # 自分で計算した途中の値（A² = [[3,−5],[5,8]]）を数で書いた行は使わない
        bad = prog(("A²", "A2", "Matrix([[3, -5], [5, 8]])"), ("答え", "R", "A2 - 5*Matrix([[2, -1], [1, 3]]) + 7*eye(2)"))
        with self.assertRaises(C.ProgramError) as cm:
            C.check_program(bad, Q)
        self.assertIn("numbers_not_in_question", str(cm.exception))
        C.check_program(P1, Q)

    def test_indices_fractions_and_roots(self):
        q = "A=[[1,2,0],[3,1,2],[0,1,1]] の (2,3) 余因子は？ 1/3 倍も"
        self.assertIsNone(rejected("Matrix([[1,2,0],[3,1,2],[0,1,1]]).cofactor(1, 2)", q))
        self.assertIsNone(rejected("Matrix([[1,2,0],[3,1,2],[0,1,1]])[1, 2] * Rational(1, 3)", q))
        self.assertIsNotNone(rejected("Rational(1, 7)", q))
        self.assertIsNone(rejected("sqrt(13)", "焦点が (0,√13)"))
        self.assertIsNone(rejected("sqrt(25) + sqrt(9)", "楕円 x²/25+y²/9=1"))  # NFKC で「x2/25」になっても 25 を見つける


class SameTests(unittest.TestCase):
    x, y, z = C.SYMS["x"], C.SYMS["y"], C.SYMS["z"]

    def test_values_matrices_vectors(self):
        self.assertTrue(C.same(sp.sqrt(8), 2 * sp.sqrt(2)))
        self.assertTrue(C.same(sp.Matrix([1, 2]), (1, 2)))            # 列ベクトルとタプル
        self.assertTrue(C.same(sp.Matrix([[1, 2]]), sp.Matrix([1, 2])))
        self.assertFalse(C.same(sp.Matrix([1, 2]), (2, 1)))           # ベクトルの順番は意味をもつ
        self.assertFalse(C.same(sp.Matrix([[1, 2], [3, 4]]), sp.Matrix([[1, 3], [2, 4]])))
        self.assertTrue(C.same((1 + sp.I) ** 6, -8 * sp.I))
        self.assertFalse(C.same(sp.Matrix([[1, 0], [0, 1]]), 1))

    def test_equations_up_to_a_nonzero_factor(self):
        x, y, z = self.x, self.y, self.z
        self.assertTrue(C.same(sp.Eq(2 * x - y + z, 3), sp.Eq(4 * x - 2 * y + 2 * z - 6, 0)))
        self.assertTrue(C.same(sp.Eq(y, -4 * x - 3), sp.Eq(4 * x + y + 3, 0)))
        self.assertFalse(C.same(sp.Eq(2 * x - y + z, 3), sp.Eq(2 * x - y + z, 4)))
        self.assertFalse(C.same(sp.Eq(x * y, 1), x * y - 1))         # 等式と式は比べない

    def test_solutions_sets_and_dicts(self):
        x, y = self.x, self.y
        self.assertTrue(C.same({x: 3, y: -1}, {y: -1, x: 3}))
        self.assertTrue(C.same(sp.FiniteSet(1, -2), sp.FiniteSet(-2, 1)))
        self.assertTrue(C.same({2: 1, 5: 1}, {5: 1, 2: 1}))
        A = sp.Matrix([[2, 3], [1, 4]])
        ev = A.eigenvects()
        self.assertTrue(C.same(ev, list(reversed(ev))))              # 固有値の並びは順不同
        # 数だけの並びはベクトルとして順番を比べる（解の一覧で並びが違えば一致にしない：迷ったら使わない側）
        self.assertFalse(C.same([1, -2], [-2, 1]))


class AgreementTests(unittest.TestCase):
    def test_two_writings_that_agree_give_a_tool(self):
        llm = FakeLLM(P1, P2)
        tool = C.solve_question(llm, Q)
        self.assertTrue(tool.ok, tool.extra.get("why"))
        self.assertIn("\\begin{pmatrix}0 & 0 \\\\ 0 & 0\\end{pmatrix}", tool.answer)
        self.assertEqual(sorted(t for t, _ in llm.calls), ["calc_program_1", "calc_program_2"])
        self.assertNotEqual(llm.calls[0][1], llm.calls[1][1])  # 2 回目は別の温度

    def test_disagreement_or_failure_is_not_ok(self):
        self.assertEqual(C.solve_question(FakeLLM(P1, WRONG), Q).extra["why"], "disagree")
        bad = prog(("x", "R", "__import__('os')"))
        t = C.solve_question(FakeLLM(P1, bad), Q)
        self.assertFalse(t.ok)
        self.assertIn("program2", t.extra["why"])
        t = C.solve_question(FakeLLM({"_parse_error": "no_json"}, P2), Q)
        self.assertFalse(t.ok)
        div0 = prog(("A", "A", "Matrix([[1, 2], [2, 4]])"), ("逆行列", "R", "inverse(A)"))
        t = C.solve_question(FakeLLM(div0, div0), "[[1,2],[2,4]] の逆行列")
        self.assertFalse(t.ok)
        self.assertIn("program1", t.extra["why"])


class DisplayTests(unittest.TestCase):
    def test_steps_echo_and_block(self):
        tool = C.solve_question(FakeLLM(P1, P2), Q)
        self.assertIn("A = \\begin{pmatrix}2 & -1 \\\\ 1 & 3\\end{pmatrix}", tool.echo)  # 質問の行列は読み取った条件に
        self.assertEqual([s["label"] for s in tool.steps], ["A² を計算する", "A² − 5A + 7E"])
        self.assertEqual(tool.steps[0]["after_latex"], "\\begin{pmatrix}3 & -5 \\\\ 5 & 8\\end{pmatrix}")
        text = CTL.block(tool)
        self.assertIn("① A² を計算する", text)
        self.assertIn("（検算：別の組み立ての計算でも同じ答え", text)

    def test_numbers_in_labels_are_not_shown(self):
        # 見出しに質問に無い数（モデルの計算）が入っていたら、見出しを使わない
        p = prog(("行列 A", "A", "Matrix([[2, -1], [1, 3]])"), ("A² = [[3,−5],[5,8]] になる", "A2", "A**2"),
                 ("答え", "R", "A2 - 5*A + 7*eye(2)"))
        tool = C.solve_question(FakeLLM(p, P2), Q)
        self.assertTrue(tool.ok)
        self.assertEqual(tool.steps[0]["label"], "A2 を計算する")

    def test_scalars_go_in_the_text_and_equations_in_latex(self):
        q = "a=(1,2,2) の大きさと、点 (1,0,0) を通り法線 (1,2,2) の平面の式は？"
        p = prog(("ベクトル a", "a", "Matrix([1, 2, 2])"), ("大きさ", "L", "norm(a)"),
                 ("平面の式", "E", "Eq(dot(a, Matrix([x, y, z]) - Matrix([1, 0, 0])), 0)"), ("まとめ", "ans", "(L, E)"),
                 quantity="大きさと平面の式")
        tool = C.solve_question(FakeLLM(p, p), q)
        self.assertTrue(tool.ok, tool.extra.get("why"))
        self.assertEqual(tool.steps[0]["ops"], ["3"])
        self.assertIn("x + 2 y + 2 z - 1 = 0", tool.answer)
        self.assertTrue(tool.answer.startswith("大きさと平面の式は $$"))


if __name__ == "__main__":
    unittest.main()


class CheckLineTests(unittest.TestCase):
    def test_compound_answer_is_not_printed_in_the_check_line(self):
        # (除く値, 逆行列) を並べると「a=−1 のときの逆行列」と読めた（画面の確認 i178）
        show = C._display({"steps": [], "env": {}, "final": (sp.Integer(-1), sp.Matrix([[1, 0], [0, 1]]))})
        self.assertTrue(show["final_compound"])
        self.assertEqual(C._check_text(show), "別の組み立ての計算でも同じ答えになる")

    def test_simple_answer_keeps_the_value(self):
        show = C._display({"steps": [], "env": {}, "final": sp.Integer(5)})
        self.assertIn("$5$", C._check_text(show))


class MixedAnswerTests(unittest.TestCase):
    def test_value_and_matrix_pair_is_not_printed_as_the_answer(self):
        # (−1, 逆行列) を「条件と逆行列は (−1, …)」と出すと、a=−1 で逆行列をもつと読めた（画面の確認 i178）
        a = sp.Symbol("a")
        M = sp.Matrix([[1, a], [0, 1]])
        run = {"steps": [{"label": "行列式", "name": "D", "expr": "a + 1"}, {"label": "まとめ", "name": "R", "expr": "(-1, Minv)"}],
               "env": {"D": a + 1, "R": (sp.Integer(-1), M)}, "final": (sp.Integer(-1), M)}
        show = C._display(run)
        self.assertTrue(show["final_mixed"])
        self.assertEqual([s["name"] for s in show["steps"]], ["D"])
        tool = C._tool({"quantity": "逆行列"}, show, "A の逆行列", {})
        self.assertNotIn("-1", tool.answer)
        self.assertEqual(tool.check, "別の組み立ての計算でも同じ答えになる")
        self.assertTrue(C._mixed(([sp.Integer(-1)], M)))  # 解の一覧と行列の組
        self.assertFalse(C._mixed((sp.Integer(1), sp.Integer(2))))
