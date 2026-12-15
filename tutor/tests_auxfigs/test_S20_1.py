"""S20-1「クラメルの公式：差し替える列」：例題3.5 の連立方程式（係数行列 A = (1 3 5; 3 7 11; -1 4 7)、右辺 b = (6, 16, -3)）で、
x／y／z のボタンを押すと、分子の行列式の 1 列・2 列・3 列が b に差し替わり、|A| = 4 で割った値が出る。
期待する値は、この係数と右辺から sympy で計算する（行列式・差し替えた行列式・解）。

検査していないこと：
- 列が下から入り、元の列が上へ抜けるアニメーションの動きそのもの（途中の形は数学の主張ではない）。
  ただし動いている途中に、誤った値（前の文字の結果）が出たままでないことは確かめる。
- 文字の位置・フォント・色そのもの（強調の帯は、帯の範囲にどの列の数が入っているかで確かめる）。
"""
from __future__ import annotations

import re
import unittest
from fractions import Fraction

import sympy as sp

from harness import FigureCase, norm, num, nums

A = sp.Matrix([[1, 3, 5], [3, 7, 11], [-1, 4, 7]])  # 例題3.5 の係数行列
B = sp.Matrix([6, 16, -3])  # 例題3.5 の右辺
NAMES = ["x", "y", "z"]

MUTATIONS = [
    ("右辺の成分の符号を変える", "b=[6,16,-3];", "b=[6,16,3];"),
    ("行列式の展開の符号を変える", "- m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])", "+ m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])"),
    ("差し替えに使う b の添字を変える", "k===j?b[i]:v", "k===j?b[k]:v"),
    ("商の符号を変える", 'rval.textContent="= "+num(n/dA);', 'rval.textContent="= "+num(-n/dA);'),
    ("分子に描く行列を転置にする", "var v=(k===j)?b[i]:A[i][k];", "var v=(k===j)?b[i]:A[k][i];"),
    ("左の「x =」の文字をずらす", 'vlab.textContent=names[j]+" =";', 'vlab.textContent=names[(j+1)%3]+" =";'),
    ("連立方程式の強調の列を 1 列目に固定する", '(k===j)?"hi":""', '(k===0)?"hi":""'),
    ("A の強調の帯を 1 列目に固定する", 'hlA.setAttribute("x",aColX[j]-16);', 'hlA.setAttribute("x",aColX[0]-16);'),
    ("連立方程式の先頭の係数の負号を落とす", 'if(k===0) s=(c<0?"−":"")+mag+names[k];', 'if(k===0) s=mag+names[k];'),
    ("分子の差し替えの帯を 1 列目に固定する", 'hl.setAttribute("x",nColX[j]-17);', 'hl.setAttribute("x",nColX[0]-17);'),
]

ANIM_MS = 900  # アニメーション（約 0.5 秒）が終わるのを待つ


def replaced(j: int) -> sp.Matrix:
    """A の j 列を b に差し替えた行列（クラメルの公式の分子）。"""
    m = A.copy()
    m[:, j] = B
    return m


def as_int(v: float) -> int:
    """画面の数は整数のはず（行列の成分・行列式）。整数でなければ落とす。"""
    if v != int(v):
        raise AssertionError(f"整数でない: {v}")
    return int(v)


def parse_term(s: str) -> tuple[int, str]:
    """連立方程式の 1 項（「x」「+ 3y」「− x」など）→ (係数, 文字)。"""
    t = norm(s).replace(" ", "")
    m = re.fullmatch(r"([+-]?)(\d*)([xyz])", t)
    if not m:
        raise ValueError(f"項が読めない: {s!r}")
    c = int(m.group(2) or "1")
    return (-c if m.group(1) == "-" else c), m.group(3)


class S20(FigureCase):
    FID = "S20-1"

    # ---- 読む ----
    def grid(self, selector: str, only_visible: bool = True) -> list[list[float]]:
        """SVG の text を、y（行）と x（列）の順に並べた表にする。"""
        cells = self.attrs(selector, ["x", "y", "opacity"])
        texts = [norm(t) for t in self.page.locator(selector).all_text_contents()]
        pts = [(c["y"], c["x"], as_int(num(t))) for c, t in zip(cells, texts)
               if not only_visible or c.get("opacity") in (None, 1.0)]
        rows: dict[float, list] = {}
        for y, x, v in pts:
            rows.setdefault(round(y), []).append((x, v))
        return [[v for _, v in sorted(rows[y])] for y in sorted(rows)]

    def stext(self, selector: str) -> str:
        """SVG の text 要素の文字（inner_text は SVG に使えない）。"""
        return norm(self.page.locator(selector).first.text_content())

    def col_xs(self, selector: str) -> list[float]:
        """表の列の x（左から）。"""
        return sorted({round(c["x"], 3) for c in self.attrs(selector, ["x"])})

    def band_columns(self, rect_sel: str, cell_sel: str) -> list[int]:
        """強調の帯（rect）の横の範囲に入る列の番号。"""
        r = self.attrs(rect_sel, ["x", "width"])[0]
        return [k for k, x in enumerate(self.col_xs(cell_sel)) if r["x"] <= x <= r["x"] + r["width"]]

    def system(self) -> tuple[list[list[int]], list[int], list[list[bool]]]:
        """画面の連立方程式 → (係数, 右辺, 強調された項)。"""
        coef, rhs, hi = [], [], []
        for tr in self.page.locator("#sys tr").all():
            tds = tr.locator("td")
            n = tds.count()
            row, h = [0, 0, 0], [False, False, False]
            for k in range(n - 1):
                c, name = parse_term(tds.nth(k).inner_text())
                row[NAMES.index(name)] = c
                h[NAMES.index(name)] = "hi" in (tds.nth(k).get_attribute("class") or "")
            last = norm(tds.nth(n - 1).inner_text())
            self.assertTrue(last.startswith("="), f"右辺の欄: {last!r}")
            coef.append(row)
            rhs.append(int(num(last)))
            hi.append(h)
        return coef, rhs, hi

    def choose(self, j: int) -> None:
        self.click(f"#b{j}", wait_ms=ANIM_MS)

    # ---- 検査 ----
    def test_textbook_values(self):
        # テストが使う値そのものを、係数と右辺から確かめる
        self.assertEqual(A.det(), 4)
        self.assertEqual([replaced(j).det() for j in range(3)], [20, -12, 8])
        sol = A.LUsolve(B)
        self.assertEqual(list(sol), [5, -3, 2])
        self.assertEqual([replaced(j).det() / A.det() for j in range(3)], list(sol))

    def test_static_text(self):
        self.assertEqual(self.text("h1"), "クラメルの公式：差し替える列")
        self.assertIn("見るポイント", self.text(".pt"))
        self.assertIn("差し替える", self.text(".pt"))
        coef, rhs, _ = self.system()
        self.assertEqual(sp.Matrix(coef), A, "画面の連立方程式の係数")
        self.assertEqual(rhs, list(B), "画面の連立方程式の右辺")
        # 上段の A と b と |A|
        self.assertEqual(sp.Matrix(self.grid("#Acells text", only_visible=False)), A, "上段の A")
        self.assertEqual([r[0] for r in self.grid("#bcells text", only_visible=False)], list(B), "上段の b")
        self.assertEqual(num(self.stext("#dA")), float(A.det()), "上段の |A|")
        self.assertEqual(len(self.grid("#bcells text", only_visible=False)), 3)
        # 分母の記号
        self.assertIn("|A|", self.svg_text("#fig"))

    def check_state(self, j: int):
        name = NAMES[j]
        with self.subTest(var=name):
            # 押したボタンだけが選ばれている
            for q in range(3):
                cls = self.page.locator(f"#b{q}").get_attribute("class") or ""
                self.assertEqual("on" in cls.split(), q == j, f"ボタン {NAMES[q]} の選択")
                self.assertEqual(self.text(f"#b{q}"), NAMES[q])
            # 左の「x =」
            self.assertEqual(self.stext("#vlabel"), f"{name} =")
            # 分子に見えている行列が、A の j 列を b にしたもの
            shown = sp.Matrix(self.grid("#ncells text"))
            self.assertEqual(shown, replaced(j), f"{name} の分子の行列")
            # 入ってくる列（b）は消えている（見えている数は 9 個だけ）
            self.assertEqual(self.grid("#incells text"), [], "差し替え用の列が残っている")
            # 分子・分母・商：画面の分子の行列式を、画面の行列からも計算して一致を見る
            n, d, v = num(self.stext("#rnum")), num(self.stext("#rden")), num(self.stext("#rval").lstrip("= "))
            self.assertEqual(n, float(replaced(j).det()), f"{name} の分子の値")
            self.assertEqual(n, float(shown.det()), f"{name} の分子の値が、描いた行列の行列式と違う")
            self.assertEqual(d, float(A.det()), "分母はつねに |A| = 4")
            self.assertEqual(Fraction(int(n), int(d)), Fraction(int(replaced(j).det()), int(A.det())))
            # 表示は整数（割り切れる）なので許容は 0
            self.assertEqual(v, float(replaced(j).det() / A.det()), f"{name} の値")
            self.assertTrue(norm(self.stext("#rval")).startswith("="))
            # 解が元の連立方程式を満たす側の値（ここまでの値がテストの解と一致していることの確認）
            self.assertEqual(v, float(A.LUsolve(B)[j]))
            # 強調：連立方程式の j 列目の項だけ、上段の A の j 列だけ、分子の j 列だけ
            _, _, hi = self.system()
            for row in hi:
                self.assertEqual(row, [k == j for k in range(3)], "連立方程式の強調された項")
            self.assertEqual(self.band_columns("#hlA", "#Acells text"), [j], "上段の A の強調の帯")
            self.assertEqual(self.band_columns("#hl", "#ncells text"), [j], "分子の差し替えの帯")
            # 「𝕓」の印が、差し替えた列の上にある
            lab = self.attrs("#newlab", ["x"])[0]["x"]
            xs = self.col_xs("#ncells text")
            self.assertEqual(min(range(3), key=lambda k: abs(xs[k] - lab)), j, "𝕓 の印の列")
            self.assertEqual(self.stext("#newlab"), "\U0001D553")

    def test_initial_state_is_x(self):
        self.check_state(0)

    def test_each_button(self):
        for j in (1, 2, 0, 2, 0, 1):
            self.choose(j)
            self.check_state(j)

    def test_same_button_again(self):
        self.choose(2)
        self.choose(2)
        self.check_state(2)

    def test_no_stale_result_during_animation(self):
        # 動いている途中に、前の文字の値が出たままにならない（出るなら、新しい文字の正しい値）
        self.click("#b1", wait_ms=60)
        shown = self.stext("#rnum")
        if shown:
            self.assertEqual(num(shown), float(replaced(1).det()))
        self.page.wait_for_timeout(ANIM_MS)
        self.check_state(1)


if __name__ == "__main__":
    unittest.main()
