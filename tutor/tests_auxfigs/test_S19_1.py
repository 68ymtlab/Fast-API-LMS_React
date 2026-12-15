"""S19-1「どの行・列で展開しても同じ値」：本文の例の行列式 |1 2 3; 4 0 0; 5 6 7| = 16 を、ボタンで選んだ行・列で余因子展開する図。
期待する値は、この行列から Python（sympy）で計算する。

検査していないこと：
- 項の文字の色（成分が 0 の項が灰色であること）。色そのものは検査しない決まりなので、「0 なので消える」の注記の有無で確かめる。
- 押したボタンの見た目（枠の色・太字）。見た目だけで数学の内容を持たないため。
- 帯の切り替えのアニメーションと、項の表示のフェード。途中の見た目で、数学の内容を持たないため。
"""
from __future__ import annotations

import unittest

import sympy as sp

from harness import FigureCase, norm

A = sp.Matrix([[1, 2, 3], [4, 0, 0], [5, 6, 7]])  # 本文の例の行列
DET = 16  # 本文の例の値（下の test_textbook_values で行列から確かめる）
MODES = [("1行", "r", 0), ("2行", "r", 1), ("3行", "r", 2), ("1列", "c", 0), ("2列", "c", 1), ("3列", "c", 2)]

MUTATIONS = [
    ("行列の成分を変える", "var A=[[1,2,3],[4,0,0],[5,6,7]];", "var A=[[1,2,3],[4,0,0],[5,6,8]];"),
    ("項の符号 (-1)^(i+j) の式を変える", "var sg=Math.pow(-1,(i+1)+(j+1)), m=minor(i,j)", "var sg=Math.pow(-1,(i+1)+(j+2)), m=minor(i,j)"),
    ("マスの隅の符号を入れ替える", '(sg>0?"+":"\\u2212")', '(sg<0?"+":"\\u2212")'),
    ("小行列で除く列を誤る", "if(c===j)continue;", "if(c===i)continue;"),
    ("2 次行列式の式の符号を変える", "m[0][0]*m[1][1]-m[0][1]*m[1][0]", "m[0][0]*m[1][1]+m[0][1]*m[1][0]"),
    ("合計で符号を落とす", "sum+=Math.pow(-1,(i+1)+(j+1))*A[i][j]*det2(minor(i,j));", "sum+=A[i][j]*det2(minor(i,j));"),
    ("項の (-1) のべきの表示を変える", "'+(j+1)+'</tspan>", "'+(j+2)+'</tspan>"),
    ("見出しの添字の行と列を入れ替える", 'sub=""+(i2+1)+(j2+1)', 'sub=""+(j2+1)+(i2+1)'),
    ("「0 なので消える」を付ける条件を誤る", "zero=(a===0)", "zero=(a===1)"),
    ("強調する行の帯の位置を誤る", '"translate(0,"+(idx*45)+")"', '"translate(0,"+((2-idx)*45)+")"'),
    ("画面の固定の合計を変える", "どの行・列を選んでも 合計 = 16", "どの行・列を選んでも 合計 = 18"),
]


def ranks(vals: list[float]) -> list[int]:
    """座標の値を、小さい順の段の番号（0, 1, 2）に。同じ段は 3 px 以内。"""
    levels: list[float] = []
    for v in sorted(vals):
        if not levels or v - levels[-1] > 3:
            levels.append(v)
    return [min(range(len(levels)), key=lambda k: abs(levels[k] - v)) for v in vals]


def cell_grid(items: list[dict]) -> dict[tuple[int, int], str]:
    """{x, y, t} の 9 個を、座標の並びで (行, 列) → 文字に。"""
    rs, cs = ranks([d["y"] for d in items]), ranks([d["x"] for d in items])
    return {(r, c): d["t"] for d, r, c in zip(items, rs, cs)}


def to_int(s: str) -> int:
    return int(norm(s).replace(" ", ""))


class S19(FigureCase):
    FID = "S19-1"

    def matrix_cells(self):
        """行列のマスの数と、隅の符号（数の text と、符号の text）。"""
        items = self.page.locator("#cells text").evaluate_all(
            "els => els.map(e => ({x: +e.getAttribute('x'), y: +e.getAttribute('y'), t: e.textContent}))")
        numbers = [d for d in items if norm(d["t"]).lstrip("-").isdigit()]
        signs = [d for d in items if norm(d["t"]) in ("+", "-")]
        return numbers, signs

    def terms(self):
        """下に並ぶ項を 1 つずつ：成分 a、(-1) のべきの文字、小行列（2×2）、項の値、「消える」の注記の有無。"""
        raw = self.page.locator("#terms svg").evaluate_all("""svgs => svgs.map(s => Array.from(s.querySelectorAll(':scope > text')).map(e => ({
            x: +e.getAttribute('x'), y: +e.getAttribute('y'), t: e.textContent,
            sup: e.querySelector('tspan') ? e.querySelector('tspan').textContent : null})))""")
        out = []
        for texts in raw:
            a = [d for d in texts if norm(d["t"]).endswith("×") and norm(d["t"]) != "×"]
            pw = [d for d in texts if d["sup"] is not None]
            entries = [d for d in texts if norm(d["t"]).lstrip("-").isdigit()]
            val = [d for d in texts if norm(d["t"]).startswith("=")]
            self.assertEqual((len(a), len(pw), len(entries), len(val)), (1, 1, 4, 1), f"項の形が読めない: {texts}")
            rs, cs = ranks([d["y"] for d in entries]), ranks([d["x"] for d in entries])
            m = [[None, None], [None, None]]
            for d, r, c in zip(entries, rs, cs):
                m[r][c] = to_int(d["t"])
            out.append(dict(
                a=to_int(norm(a[0]["t"])[:-1]),
                base=norm(pw[0]["t"])[: len(norm(pw[0]["t"])) - len(norm(pw[0]["sup"]))].replace(" ", ""),
                sup=norm(pw[0]["sup"]).replace(" ", ""),
                minor=m,
                val=to_int(norm(val[0]["t"])[1:]),
                vanish=any("消える" in d["t"] for d in texts),
            ))
        return out

    def select(self, k: int) -> None:
        self.click(f"#btns button:nth-child({k + 1})", wait_ms=500)

    def test_textbook_values(self):
        # 本文の例：2 行での展開は 4 × (-1)^(2+1) × |2 3; 6 7| = 16、行列式そのものも 16
        self.assertEqual(A.det(), DET)
        self.assertEqual(4 * (-1) ** (2 + 1) * sp.Matrix([[2, 3], [6, 7]]).det(), DET)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("どの行・列で展開しても同じ値", body)
        self.assertIn("0 が多い行や列を選べば計算が楽", body)
        self.assertIn("符号は市松模様", body)
        self.assertIn(f"どの行・列を選んでも 合計 = {DET}", body)
        self.assertEqual([norm(b) for b in self.page.locator("#btns button").all_inner_texts()], [m[0] for m in MODES])

    def test_matrix_entries_and_checkerboard_signs(self):
        numbers, signs = self.matrix_cells()
        self.assertEqual((len(numbers), len(signs)), (9, 9))
        g = cell_grid(numbers)
        for i in range(3):
            for j in range(3):
                self.assertEqual(to_int(g[(i, j)]), int(A[i, j]), f"マス ({i + 1},{j + 1}) の数")
        s = cell_grid(signs)
        for i in range(3):
            for j in range(3):
                want = "+" if (-1) ** ((i + 1) + (j + 1)) > 0 else "-"
                self.assertEqual(norm(s[(i, j)]), want, f"マス ({i + 1},{j + 1}) の隅の符号")

    def test_every_row_and_column_expansion(self):
        for k, (label, kind, idx) in enumerate(MODES):
            self.select(k)
            with self.subTest(mode=label):
                cells = [(idx, t) if kind == "r" else (t, idx) for t in range(3)]
                ts = self.terms()
                self.assertEqual(len(ts), 3)
                total = 0
                for (i, j), t in zip(cells, ts):
                    sign = (-1) ** ((i + 1) + (j + 1))
                    minor = A.minor_submatrix(i, j)
                    want_val = sign * int(A[i, j]) * int(minor.det())
                    total += want_val
                    self.assertEqual(t["a"], int(A[i, j]), f"({i + 1},{j + 1}) 成分")
                    self.assertEqual(t["base"], "(-1)", "(-1) のべき")
                    self.assertEqual(t["sup"], f"{i + 1}+{j + 1}", f"({i + 1},{j + 1}) の (-1) のべき")
                    self.assertEqual(t["minor"], [[int(minor[r, c]) for c in range(2)] for r in range(2)],
                                     f"({i + 1},{j + 1}) の小行列")
                    self.assertEqual(t["val"], want_val, f"({i + 1},{j + 1}) の項の値")
                    self.assertEqual(t["vanish"], A[i, j] == 0, f"({i + 1},{j + 1})：0 の項にだけ「消える」の注記")
                self.assertEqual(total, DET)
                self.assertEqual(norm(self.text("#sum")).replace(" ", ""), f"合計={DET}")
                # 見出し：定理の形 a_ij ã_ij の和。添字は選んだ行（列）のもの
                subs = "+".join(f"a{i + 1}{j + 1}ã{i + 1}{j + 1}" for i, j in cells)
                self.assertEqual(self.text("#head").replace(" ", ""), f"{label}での展開：{subs}")

    def test_initial_state_is_row_2(self):
        # 最初は本文の例と同じ 2 行での展開
        self.assertTrue(self.text("#head").startswith("2行での展開"))
        ts = self.terms()
        self.assertEqual([t["a"] for t in ts], [4, 0, 0])
        self.assertEqual([t["val"] for t in ts], [DET, 0, 0])
        self.assertEqual(norm(self.text("#sum")).replace(" ", ""), f"合計={DET}")

    def test_highlight_band_covers_the_selected_row_or_column(self):
        def centers():
            return self.page.locator("#cells text").evaluate_all(
                """els => els.filter(e => /^\\d+$/.test(e.textContent.trim())).map(e => {
                    const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })""")

        def band():
            return self.page.evaluate("""() => {
                for (const id of ['rowBand', 'colBand']) {
                    const e = document.getElementById(id);
                    if (getComputedStyle(e).opacity !== '0' && e.getAttribute('opacity') !== '0') {
                        const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; } }
                return null; }""")

        for k, (label, kind, idx) in enumerate(MODES):
            self.select(k)
            with self.subTest(mode=label):
                b = band()
                self.assertIsNotNone(b, "帯が見えない")
                pts = centers()
                rs, cs = ranks([p[1] for p in pts]), ranks([p[0] for p in pts])
                for p, r, c in zip(pts, rs, cs):
                    inside = b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]
                    want = (r == idx) if kind == "r" else (c == idx)
                    self.assertEqual(inside, want, f"マス ({r + 1},{c + 1}) が帯の{'中' if want else '外'}にない")


if __name__ == "__main__":
    unittest.main()
