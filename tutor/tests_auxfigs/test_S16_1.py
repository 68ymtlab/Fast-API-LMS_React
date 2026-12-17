"""S16-1「1行での展開：どこを消すか」：教科書の例題3.1 の4次行列式（値 96）を 1 行で展開する図。
1 行の a1k をタップすると、1 行と k 列が灰色になり、残りの 3 次の小行列式・符号 (-1)^(1+k)・余因子・項の値が右に出て、
下の式に項が埋まる。期待する値は、例題の行列から sympy で計算する（小行列式・余因子・行列式）。

検査していないこと：
- 枠と数字が小行列式の位置へ動くアニメーションの途中の様子（見た目の動きで、数の正しさは動いたあとの状態で確かめる）。
- 文字の大きさ・色の濃さ・タップの目印の細い枠（レイアウトと見た目のみ。色は「消した行・列」「選んだ成分」を見分けるのにだけ使う）。
- 下の説明文（操作の案内で、数学の内容を含まない）。
"""
from __future__ import annotations

import unittest

import sympy as sp

from harness import FigureCase, norm

A = sp.Matrix([[3, 2, 1, 0], [0, 3, 2, 1], [1, 0, 3, 2], [2, 1, 0, 3]])  # 教科書の例題3.1 の行列
MINOR = [A.minor_submatrix(0, k) for k in range(4)]  # 1 行と k+1 列を除いた 3 次の行列
M = [int(m.det()) for m in MINOR]  # 小行列式
SGN = [(-1) ** (1 + (k + 1)) for k in range(4)]  # (-1)^(1+k)（k は 1 始まり）
COF = [SGN[k] * M[k] for k in range(4)]  # 余因子 ã1k
DET = int(A.det())

GRAY, ACC, INK = "#b2b2b2", "#0b5394", "#111111"  # 要素を見分けるためだけに使う色（消した・選んだ・残る）

MUTATIONS = [
    ("行列の成分を変える", "var A=[[3,2,1,0],[0,3,2,1],[1,0,3,2],[2,1,0,3]];", "var A=[[3,2,1,0],[0,3,2,1],[1,0,3,2],[2,1,1,3]];"),
    ("符号 (-1)^(1+k) を (-1)^k にする", "Math.pow(-1,1+(k+1))", "Math.pow(-1,(k+1))"),
    ("小行列式に残す行を間違える（1 行でなく 4 行を消す）", "for(var i=1;i<4;i++){var r=[],s=[];", "for(var i=0;i<3;i++){var r=[],s=[];"),
    ("3 次行列式の計算の符号を変える", "- m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])", "+ m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])"),
    ("符号の指数の表示を変える", '[""+(2+k),"sup"]', '[""+(1+k),"sup"]'),
    ("下の式の項の間の符号を逆にする", '(sgn[k]>0?" + ":" "+MINUS+" ")', '(sgn[k]<0?" + ":" "+MINUS+" ")'),
    ("灰色にする列を 1 つずらす", "((i===0||j===k)?GRAY:INK)", "((i===0||j===(k+1)%4)?GRAY:INK)"),
    ("「何行・何列を除く」の表示を変える", '"1行・"+kk+"列を除く"', '"2行・"+kk+"列を除く"'),
    ("4 項の和を変える", "return a+b;},0);", "return a+b;},1);"),
]


def paren(v: int) -> str:
    return f"({v})" if v < 0 else str(v)


class S16(FigureCase):
    FID = "S16-1"
    ANIM_MS = 900  # 小行列式へ移るアニメーション（0.56 秒）が終わるまで待つ

    def texts(self):
        """SVG の文字を、並び順のまま [文字, x, y, 色]。"""
        return self.page.locator("#fig").evaluate(
            "s=>[...s.querySelectorAll('text')].map(t=>[t.textContent,+t.getAttribute('x'),+t.getAttribute('y'),t.getAttribute('fill')])")

    def state(self):
        """符号の行（左から）、4×4 の行列（行・列に並べ直し、色つき）、右の 3×3（並べ直し）、右の式 4 行、下の式。"""
        ts = [[norm(t[0]), t[1], t[2], t[3]] for t in self.texts()]
        i_term = next(i for i, t in enumerate(ts) if "×" in t[0])  # 右の式の最初の行（a1k × ã1k = …）
        i_del = next(i for i, t in enumerate(ts) if "除く" in t[0])
        signs = sorted([t for t in ts[:i_term] if t[0] in ("+", "-")], key=lambda t: t[1])
        ents = [t for t in ts[:i_term] if t[0].isdigit()]
        cops = [t for t in ts[i_del + 1:] if t[0].lstrip("-").isdigit()]
        self.assertEqual((len(signs), len(ents), len(cops)), (4, 16, 9), "符号・成分・小行列式の数の個数")
        grid = self.to_grid(ents, 4)
        mgrid = self.to_grid(cops, 3)
        right = [t[0] for t in ts[i_term:i_del + 1]]
        return signs, grid, mgrid, right, self.text("#eq")

    def to_grid(self, items, n):
        """位置（上から、左から）で n×n に並べる。行ごとに y がそろっていることも確かめる。"""
        rows = sorted(items, key=lambda t: (round(t[2], 1), t[1]))
        out = [sorted(rows[r * n:(r + 1) * n], key=lambda t: t[1]) for r in range(n)]
        for r in out:
            self.assertLess(max(t[2] for t in r) - min(t[2] for t in r), 1.0, "行の数字の高さがそろっていない")
        return out

    def pick(self, k: int):
        """1 行の k 番目（0 始まり）の成分をタップする。"""
        self.click(f"#fig rect[style*=cursor] >> nth={k}", wait_ms=self.ANIM_MS)

    def check_selected(self, k: int):
        """a1(k+1) を選んだ状態の数・式・色分けを、行列から計算した値と比べる。"""
        signs, grid, mgrid, right, eq = self.state()
        kk = k + 1
        # 4×4 の行列そのものが例題の行列
        self.assertEqual([[int(t[0]) for t in r] for r in grid], A.tolist(), "4×4 の行列")
        # 符号の行が + - + -（(-1)^(1+k)）で、各列の真上にある
        self.assertEqual([t[0] for t in signs], ["+" if s > 0 else "-" for s in SGN], "符号の行")
        for j in range(4):
            self.assertLess(abs(signs[j][1] - grid[0][j][1]), 1.0, "符号が列の真上にない")
        # 消すのは 1 行と k 列だけ（灰色）、a1k は強調、ほかは残る
        for i in range(4):
            for j in range(4):
                want = ACC if (i, j) == (0, k) else (GRAY if i == 0 or j == k else INK)
                self.assertEqual(grid[i][j][3], want, f"k={kk} の ({i + 1},{j + 1}) 成分の色分け（消す・選ぶ・残る）")
        self.assertEqual([t[3] for t in signs].count(ACC), 1)
        self.assertEqual(signs[k][3], ACC, "強調した符号が選んだ列のものでない")
        # 選んだ成分の破線の枠が k 列にある
        box = self.attrs("#fig rect[stroke-dasharray]", ["x", "width"])[0]
        self.assertLess(abs(box["x"] + box["width"] / 2 - grid[0][k][1]), 1.0, "破線の枠の列")
        # 右の 3×3 が、1 行と k 列を除いた小行列（成分も並びも）
        self.assertEqual([[int(t[0]) for t in r] for r in mgrid], MINOR[k].tolist(), f"k={kk} の小行列")
        # 右の式：a1k × ã1k = 項 / ã1k = (-1)^(1+k) × / = (-1)^(1+k の値) × 小行列式 / = 余因子 / 1行・k列を除く
        a = int(A[0, k])
        self.assertEqual(right, [
            f"{a} × ã1{kk} = {a * COF[k]}",
            f"ã1{kk} = (-1)1+{kk} ×",
            f"= (-1){1 + kk} × {paren(M[k])}",
            f"= {COF[k]}",
            f"1行・{kk}列を除く",
        ], f"k={kk} の右の式")
        return eq

    def eq_want(self, picked: set[int]) -> str:
        """下の式：選んだ項は a1k×(小行列式)、まだの項は □。項の間は (-1)^(1+k) の符号。全部そろったら = 行列式。"""
        s = ""
        for k in range(4):
            if k:
                s += " + " if SGN[k] > 0 else " - "
            s += f"{int(A[0, k])}×{paren(M[k])}" if k in picked else "□"
        if len(picked) == 4:
            s += f" = {DET}"
        return norm(s)

    # ---- テスト ----
    def test_textbook_values(self):
        # 例題3.1：値は 96、展開の小行列式は 28, -4, 4（4 項目は係数 0）
        self.assertEqual(DET, 96)
        self.assertEqual(M[:3], [28, -4, 4])
        self.assertEqual(3 * 28 - 2 * (-4) + 4, DET)
        self.assertEqual(sum(int(A[0, k]) * COF[k] for k in range(4)), DET)

    def test_static_text(self):
        self.assertEqual(self.text("h1"), "1行での展開：どこを消すか")
        self.assertEqual(self.text(".point"), "見るポイント：a1k を選ぶと、1行と k 列が消えて残りが小行列式になる")
        labels = " ".join(self.svg_text("#fig"))
        self.assertIn("← 符号 (-1)1+k", labels)

    def test_initial_state_is_a11(self):
        eq = self.check_selected(0)
        self.assertEqual(eq, self.eq_want({0}))

    def test_each_column_one_by_one_then_sum_is_96(self):
        picked = {0}
        for k in (2, 1, 3):  # 順番を変えて押しても、式の位置に正しく埋まる
            self.pick(k)
            picked.add(k)
            with self.subTest(k=k + 1):
                eq = self.check_selected(k)
                self.assertEqual(eq, self.eq_want(picked))
        self.assertTrue(eq.endswith(f"= {DET}"))
        self.assertEqual(eq, "3×28 - 2×(-4) + 1×4 - 0×20 = 96")
        # 選び直しても、同じ列の値が出る
        self.pick(0)
        self.assertEqual(self.check_selected(0), self.eq_want({0, 1, 2, 3}))

    def test_reset(self):
        for k in (1, 2, 3):
            self.pick(k)
        self.click("#reset", wait_ms=self.ANIM_MS)
        eq = self.check_selected(0)
        self.assertEqual(eq, self.eq_want({0}))
        self.assertNotIn("=", eq, "全部そろう前に和が出ている")


if __name__ == "__main__":
    unittest.main()
