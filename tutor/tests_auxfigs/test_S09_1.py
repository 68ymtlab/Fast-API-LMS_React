"""S09-1「行列の積はどの行×どの列か」：教科書の例 A = (1 2; 3 4), B = (5 6; 7 8), AB = (19 22; 43 50)。
AB のマスを選ぶと、A の i 行と B の k 列が帯で光り、a_i1·b_1k + a_i2·b_2k = (AB)_ik の式が出る。
期待する値は、A・B の成分から Python（sympy）で計算する。

検査していないこと：
- 式が上から「流れてくる」動き（アニメーション）：見た目の動きで、数学の値ではないので見ない。
- 帯の色・実線/破線の別：色そのものは検査しない決まり（色は要素を選ぶのにだけ使う）。
  式の数の色分け（A の数が赤・B の数が青）も同じ理由で見ない。値の並び（a_i1·b_1k + a_i2·b_2k の順）で確かめる。
"""
from __future__ import annotations

import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([[1, 2], [3, 4]])  # 教科書の例
B = sp.Matrix([[5, 6], [7, 8]])  # 教科書の例
AB = A * B
ORDER = [(0, 0), (0, 1), (1, 0), (1, 1)]  # 「次のマス」で巡る順（計画：(1,1)→(1,2)→(2,1)→(2,2)）

ROW_COLOR = "#c0392b"  # A の行の帯（選ぶのにだけ使う）
COL_COLOR = "#1f6fb2"  # B の列の帯（選ぶのにだけ使う）

MUTATIONS = [
    ("B の成分を変える", "var B = [[5,6],[7,8]];", "var B = [[5,6],[7,9]];"),
    ("積の式を A·Bᵀ にする", "C[i][k]=A[i][0]*B[0][k]+A[i][1]*B[1][k];", "C[i][k]=A[i][0]*B[k][0]+A[i][1]*B[k][1];"),
    ("A の帯を k 行にずらす", "y:cellY(i)+2, width:2*CW+6", "y:cellY(k)+2, width:2*CW+6"),
    ("B の帯を i 列にずらす", "x:cellX(xB,k)+2", "x:cellX(xB,i)+2"),
    ("AB の選択マスの枠を転置の位置に", "x:cellX(xC,k)+2, y:cellY(i)+2", "x:cellX(xC,i)+2, y:cellY(k)+2"),
    ("式の B の数を k 行から取る", "b1=B[0][k], b2=B[1][k]", "b1=B[k][0], b2=B[k][1]"),
    ("式の答えを (k,i) 成分にする", "{t:String(C[i][k]), c:INK}", "{t:String(C[k][i]), c:INK}"),
    ("「A の … 行」の番号を k にする", '"A の "+(i+1)+" 行（実線）"', '"A の "+(k+1)+" 行（実線）"'),
    ("「AB の (i, k) 成分」を逆にする", '"→ AB の ("+(i+1)+", "+(k+1)+") 成分"', '"→ AB の ("+(k+1)+", "+(i+1)+") 成分"'),
    ("タップしたマスの行と列を取り違える", 'hit.setAttribute("data-i",p); hit.setAttribute("data-k",q);',
     'hit.setAttribute("data-i",q); hit.setAttribute("data-k",p);'),
]

_BOXES = """els => els.map(e => { const b = e.getBBox();
  return {id: e.id || '', t: (e.textContent || '').trim(), x: b.x, y: b.y, w: b.width, h: b.height,
          stroke: e.getAttribute('stroke'), fill: e.getAttribute('fill'), cx: b.x + b.width / 2, cy: b.y + b.height / 2}; })"""


def inside(p, r):
    return r["x"] <= p["cx"] <= r["x"] + r["w"] and r["y"] <= p["cy"] <= r["y"] + r["h"]


class S09(FigureCase):
    FID = "S09-1"

    # ---- 読む ----
    def cells(self):
        """行列の成分の文字（id が a00…, b00…, c00…）を、SVG の中の箱つきで。"""
        return {d["id"]: d for d in self.page.locator("#fig text[id]").evaluate_all(_BOXES)}

    def shown_matrix(self, cells, prefix):
        return sp.Matrix(2, 2, lambda i, j: int(cells[f"{prefix}{i}{j}"]["t"]))

    def state(self):
        """光っている A の行・B の列・AB の枠のマス（帯の中に入っている成分の文字から決める）、呼び名、式。"""
        cells = self.cells()
        rects = self.page.locator("#fig rect").evaluate_all(_BOXES)
        row = [r for r in rects if r["stroke"] == ROW_COLOR]
        col = [r for r in rects if r["stroke"] == COL_COLOR]
        self.assertEqual((len(row), len(col)), (1, 1), "A の帯・B の帯がちょうど 1 つずつ")
        in_row = {k for k, p in cells.items() if inside(p, row[0])}
        in_col = {k for k, p in cells.items() if inside(p, col[0])}
        frames = [r for r in rects if r["stroke"] == "#111" and r["fill"] == "none"]
        in_frame = [{k for k, p in cells.items() if inside(p, r)} for r in frames]
        in_frame = [s for s in in_frame if s]  # 式の下地の枠は成分を含まない
        texts = self.svg_text("#fig")
        formula = norm("".join(self.page.locator("#fig > g:last-of-type text").all_text_contents()))
        return in_row, in_col, in_frame, texts, formula

    def check_selected(self, i, k):
        in_row, in_col, in_frame, texts, formula = self.state()
        cells = self.cells()
        a, b, c = (self.shown_matrix(cells, p) for p in "abc")
        with self.subTest(cell=(i + 1, k + 1)):
            # 帯が覆う成分は、A の i 行の 2 数だけ・B の k 列の 2 数だけ
            self.assertEqual(in_row, {f"a{i}0", f"a{i}1"}, "A の帯が覆う成分")
            self.assertEqual(in_col, {f"b0{k}", f"b1{k}"}, "B の帯が覆う成分")
            # AB の枠は (i, k) のマスだけを囲む
            self.assertEqual(in_frame, [{f"c{i}{k}"}], "AB の選んだマスの枠")
            # 呼び名
            joined = " ".join(texts)
            self.assertIn(f"A の {i + 1} 行", joined)
            self.assertIn(f"B の {k + 1} 列", joined)
            self.assertIn(f"AB の ({i + 1}, {k + 1}) 成分", joined)
            # 式：a_i1·b_1k + a_i2·b_2k = (AB)_ik（教科書の A, B から計算）
            want = f"{A[i, 0]}·{B[0, k]} + {A[i, 1]}·{B[1, k]} = {AB[i, k]}"
            self.assertEqual(formula, want, "計算式")
            # 式の数が、光っている行・列の数そのもの（画面の A・B から）
            self.assertEqual([int(v) for v in nums(formula.replace("·", " "))],
                             [int(v) for v in (a[i, 0], b[0, k], a[i, 1], b[1, k], c[i, k])])

    # ---- テスト ----
    def test_textbook_values(self):
        # 教科書の例の答え（テストの期待値そのもの）
        self.assertEqual(AB, sp.Matrix([[19, 22], [43, 50]]))

    def test_static_matrices_and_text(self):
        cells = self.cells()
        self.assertEqual(self.shown_matrix(cells, "a"), A, "画面の A")
        self.assertEqual(self.shown_matrix(cells, "b"), B, "画面の B")
        self.assertEqual(self.shown_matrix(cells, "c"), AB, "画面の AB が A×B")
        # 成分の並び：(i, j) 成分が i 行 j 列の位置（左→右が列、上→下が行）
        for p in "abc":
            with self.subTest(matrix=p):
                self.assertLess(cells[f"{p}00"]["cx"], cells[f"{p}01"]["cx"])
                self.assertLess(cells[f"{p}10"]["cx"], cells[f"{p}11"]["cx"])
                self.assertLess(cells[f"{p}00"]["cy"], cells[f"{p}10"]["cy"])
                self.assertLess(cells[f"{p}01"]["cy"], cells[f"{p}11"]["cy"])
                self.assertAlmostEqual(cells[f"{p}00"]["cy"], cells[f"{p}01"]["cy"], delta=1)
        # A, B, =, AB が左から順に並ぶ（A B = AB の式になっている）
        self.assertLess(cells["a01"]["cx"], cells["b00"]["cx"])
        self.assertLess(cells["b01"]["cx"], cells["c00"]["cx"])
        texts = self.svg_text("#fig")
        self.assertIn("=", texts)
        for name in ("A", "B", "AB"):
            self.assertIn(name, texts)
        body = self.body_text()
        self.assertIn("行列の積はどの行×どの列か", body)
        self.assertIn("見るポイント：光っている行と列の組が、答えの1マスを作っている", body)

    def test_initial_state_is_1_1(self):
        self.check_selected(0, 0)

    def test_next_button_cycles_the_four_cells(self):
        for n in range(1, 6):  # 4 マスを巡って (1,1) に戻る
            self.click("#next", wait_ms=500)
            self.check_selected(*ORDER[n % 4])

    def test_tapping_each_cell_selects_it(self):
        for i, k in [(1, 1), (0, 1), (1, 0), (0, 0)]:
            # 画面の AB の (i, k) の数の上を押す（属性ではなく、見えている位置で選ぶ）
            self.click(f"#c{i}{k}", wait_ms=500)
            self.check_selected(i, k)


if __name__ == "__main__":
    unittest.main()
