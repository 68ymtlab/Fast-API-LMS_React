"""S12-1「順番を変えると行き先が違う」：教科書の例の行列 A = (1 -1; 1 1)（f）、B = (0 1; 1 0)（g）で、
点 P(2, 1) を f→g（g∘f、表現行列 BA）と g→f（f∘g、表現行列 AB）の順に移したときの途中の像と最終像。
期待する値は、この 2 つの行列と P から Python（sympy）で計算する。

検査していないこと：
- アニメーションの途中（線が伸びている最中）の線の位置。終わった状態の線と点で確かめているので、途中は見ない
  （時間に左右されて不安定になるため）。
- 文字・点の置き場所（線と重ならない側に置くかどうか）と色そのもの。レイアウトの事柄なので決まりにより見ない
  （色は、どの点・線・文字かを選ぶのにだけ使う）。
- 計画の「−5 ≤ x, y ≤ 5」の表示範囲。図は −3 ≤ x ≤ 4、−1 ≤ y ≤ 4 で、使う点はすべて入る。範囲は数学の正誤ではないので見ない
  （代わりに、使う点がすべて方眼の中に描かれていることを確かめる）。
"""
from __future__ import annotations

import math
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([[1, -1], [1, 1]])  # 教科書の例の f の行列
B = sp.Matrix([[0, 1], [1, 0]])  # 教科書の例の g の行列
P = sp.Matrix([2, 1])  # 図の計画の初期点
BA_TEXTBOOK = sp.Matrix([[1, 1], [1, -1]])  # 本文に書いてある積（test_textbook_values で確かめる）
AB_TEXTBOOK = sp.Matrix([[-1, 1], [1, 1]])

# 順番 → (表現行列の名前, 表現行列, 1 段目の像, 最終像, 1 段目・2 段目の変換のラベル, 合成の記号, ボタン)
ORDERS = {
    "fg": ("BA", B * A, A * P, B * (A * P), ("f（A）", "g（B）"), "g∘f", "#bfg"),
    "gf": ("AB", A * B, B * P, A * (B * P), ("g（B）", "f（A）"), "f∘g", "#bgf"),
}
OTHER = {"fg": "gf", "gf": "fg"}
GHOST_LABEL = {"fg": "f→g なら", "gf": "g→f なら"}  # 相手側の最終像に添える言葉

BLACK, GRAY, RED = "#111", "#666", "#c01010"

MUTATIONS = [
    ("A の成分を変える", "var A=[[1,-1],[1,1]]", "var A=[[1,-1],[1,2]]"),
    ("積の計算を M N^T にする", "s+=M[i][k]*N[k][j]", "s+=M[i][k]*N[j][k]"),
    ("f→g の最終像を A(Bx) にする", "pts:[P0, mv(A,P0), mv(B,mv(A,P0))]", "pts:[P0, mv(A,P0), mv(A,mv(B,P0))]"),
    ("g→f の途中の像を Ax にする", "pts:[P0, mv(B,P0), mv(A,mv(B,P0))]", "pts:[P0, mv(A,P0), mv(A,mv(B,P0))]"),
    ("表現行列の名前を入れ替える", 'name:"BA"', 'name:"AB"'),
    ("段の変換のラベルを入れ替える", 'steps:["f（A）","g（B）"]', 'steps:["g（B）","f（A）"]'),
    ("合成の記号を逆にする", 'ord:"g<span class=\\"co\\">∘</span>f', 'ord:"f<span class=\\"co\\">∘</span>g'),
    ("負の符号を消す", 'String(v).replace("-","−")', 'String(v).replace("-","")'),
    ("薄く残す点を相手の途中の像にする", "var op=other.pts[2];", "var op=other.pts[1];"),
    ("P のラベルを変える", '"P(2, 1)"', '"P(1, 2)"'),
    ("線の y の伸び方を x と同じにする", "ey=p[1]+(q[1]-p[1])*t", "ey=p[1]+(q[0]-p[0])*t"),
    ("y を下向きに描く", "function Y(y){return OY-S*y;}", "function Y(y){return OY+S*y;}"),
]


def vec(m) -> tuple[float, float]:
    return float(m[0]), float(m[1])


def fmt(v) -> str:
    """画面の座標の書き方（norm したあと）：(x, y)。"""
    return f"({int(v[0])}, {int(v[1])})"


class S12(FigureCase):
    FID = "S12-1"
    ANIM_MS = 1000  # 1 段のアニメーションは 650ms。余裕を見て待つ

    # ---- 読む ----
    def mat(self, sel: str) -> sp.Matrix:
        cells = [norm(t) for t in self.page.locator(f"{sel} .g span").all_text_contents()]
        self.assertEqual(len(cells), 4, f"{sel} の成分の数")
        return sp.Matrix(2, 2, [int(nums(c)[0]) for c in cells])

    def frame(self):
        """方眼から、原点（SVG の座標）と 1 目盛りの長さを読む（縮尺によらず比べるため）。"""
        ls = self.lines("#fig line")
        grid = [l for l in ls if l["stroke"] == "#ddd"]
        xs = sorted({l["x1"] for l in grid if l["x1"] == l["x2"]})
        ys = sorted({l["y1"] for l in grid if l["y1"] == l["y2"]})
        steps = [b - a for a, b in zip(xs, xs[1:])] + [b - a for a, b in zip(ys, ys[1:])]
        u = steps[0]
        for s in steps:
            self.assertLess(abs(s - u), 1e-6, "方眼の間隔がそろっていない")
        axes = [l for l in ls if l["stroke"] == BLACK]
        ox = [l["x1"] for l in axes if l["x1"] == l["x2"]][0]
        oy = [l["y1"] for l in axes if l["y1"] == l["y2"]][0]
        return ox, oy, u, (xs[0], xs[-1], ys[0], ys[-1])

    def to_math(self, fr, x, y):
        ox, oy, u, _ = fr
        return (x - ox) / u, (oy - y) / u

    def dots(self, fr):
        """描いた点：塗りの色ごと（数学の座標）と、白抜きの破線の点（もう一方の最終像）。"""
        out = {"black": [], "gray": [], "red": [], "ghost": []}
        for c in self.attrs("#fig circle", ["cx", "cy", "fill", "stroke", "stroke-dasharray"]):
            p = self.to_math(fr, c["cx"], c["cy"])
            if c["fill"] == "#fff" and c["stroke"] == RED:
                out["ghost"].append(p)
            elif c["fill"] == BLACK:
                out["black"].append(p)
            elif c["fill"] == GRAY:
                out["gray"].append(p)
            elif c["fill"] == RED:
                out["red"].append(p)
        return out

    def segs(self):
        ls = self.lines("#fig line")
        return [l for l in ls if l["stroke"] == GRAY], [l for l in ls if l["stroke"] == RED]

    def texts_by_fill(self):
        js = "els => els.map(e => [e.getAttribute('fill'), e.textContent])"
        return [(f, norm(t)) for f, t in self.page.locator("#fig text").evaluate_all(js)]

    def choose(self, order: str):
        self.click(ORDERS[order][6])

    def step(self):
        self.click("#bstep", wait_ms=self.ANIM_MS)

    # ---- 確かめる ----
    def assertDot(self, got, want, msg):
        # 点の中心は viewBox の整数に近い座標（縮尺 44）。1 目盛りの 1/100 まで一致すること
        self.assertClose(got, vec(want), 0.01, msg)

    def assertSeg(self, line, fr, p, q, msg):
        """描いた線分：始点が p、向きが p→q、終点が q の手前（矢じりのために少し手前で止める）。"""
        _, _, u, _ = fr
        start = self.to_math(fr, line["x1"], line["y1"])
        self.assertClose(start, vec(p), 0.01, f"{msg}：始点")
        d = (line["dx"] / u, line["dy"] / u)
        w = (float(q[0] - p[0]), float(q[1] - p[1]))
        L, W = math.hypot(*d), math.hypot(*w)
        # 向きが同じ（外積が 0 に近く、内積が正）
        self.assertLess(abs(d[0] * w[1] - d[1] * w[0]) / (L * W), 0.01, f"{msg}：向き {d} / {w}")
        self.assertGreater(d[0] * w[0] + d[1] * w[1], 0, f"{msg}：向きが逆")
        # 長さ：q の手前 8px（= 8/44 目盛り）で止める。止める幅は 1/2 目盛りより小さいこと
        self.assertLess(L, W + 0.01, f"{msg}：q を越えている")
        self.assertGreater(L, W - 0.5, f"{msg}：q まで届いていない")

    def check_done(self, order: str):
        """2 段とも終わった状態：表示・点・線・ラベルがすべて行列の積に一致する。"""
        name, M, p1, p2, (s1, s2), comp, _ = ORDERS[order]
        o = OTHER[order]
        fr = self.frame()
        # 表現行列の表示
        self.assertIn(f"表現行列 {name} =", self.text("#matname"))
        self.assertEqual(self.mat("#mat"), M, "表現行列の成分")
        self.assertEqual(self.text("#ordlab").replace(" ", "")[:3], comp, "合成の記号")
        self.assertEqual(self.text("#fin"), f"最終像 {fmt(p2)}")
        # 描いた点
        d = self.dots(fr)
        self.assertEqual(len(d["black"]), 1)
        self.assertDot(d["black"][0], P, "P の点")
        self.assertEqual(len(d["gray"]), 1, "途中の像の点の数")
        self.assertDot(d["gray"][0], p1, "途中の像の点")
        self.assertEqual(len(d["red"]), 1, "最終像の点の数")
        self.assertDot(d["red"][0], p2, "最終像の点")
        self.assertEqual(len(d["ghost"]), 1, "もう一方の最終像の点の数")
        self.assertDot(d["ghost"][0], ORDERS[o][3], "もう一方の最終像の点")
        # 描いた線：P → 途中の像（灰の実線）、途中の像 → 最終像（赤の破線）
        gray, red = self.segs()
        self.assertEqual((len(gray), len(red)), (1, 1), "線の数")
        self.assertSeg(gray[0], fr, P, p1, "1 段目の線")
        self.assertEqual(gray[0]["stroke-dasharray"], "none")
        self.assertSeg(red[0], fr, p1, p2, "2 段目の線")
        self.assertNotEqual(red[0]["stroke-dasharray"], "none")
        # 文字
        tx = self.texts_by_fill()
        self.assertIn((BLACK, "P(2, 1)"), tx)
        self.assertIn((GRAY, fmt(p1)), tx)
        self.assertIn((RED, fmt(p2)), tx)
        self.assertIn((GRAY, f"1段目 {s1}"), tx)
        self.assertIn((RED, f"2段目 {s2}"), tx)
        self.assertIn((RED, f"{GHOST_LABEL[o]} {fmt(ORDERS[o][3])}"), tx)
        # 使う点がすべて方眼の中にある
        x0, x1, y0, y1 = fr[3]
        lo, hi = self.to_math(fr, x0, y1), self.to_math(fr, x1, y0)  # 方眼の左下・右上を数学の座標に
        for v in (P, p1, p2, ORDERS[o][3]):
            self.assertTrue(lo[0] <= float(v[0]) <= hi[0] and lo[1] <= float(v[1]) <= hi[1], f"{fmt(v)} が方眼の外")

    # ---- テスト ----
    def test_textbook_values(self):
        # 本文の積・計画の点を、行列から確かめる
        self.assertEqual(B * A, BA_TEXTBOOK)
        self.assertEqual(A * B, AB_TEXTBOOK)
        self.assertNotEqual(A * B, B * A)
        self.assertEqual(ORDERS["fg"][2:4], (sp.Matrix([1, 3]), sp.Matrix([3, 1])))
        self.assertEqual(ORDERS["gf"][2:4], (sp.Matrix([1, 2]), sp.Matrix([-1, 3])))
        # 最終像は表現行列を P に掛けたもの
        for name, M, p1, p2, *_ in ORDERS.values():
            self.assertEqual(M * P, p2)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("順番を変えると行き先が違う", body)
        self.assertIn("見るポイント：", body)
        self.assertEqual(self.mat("#mA"), A, "f の行列 A の表示")
        self.assertEqual(self.mat("#mB"), B, "g の行列 B の表示")
        self.assertIn("f：A =", body)
        self.assertIn("g：B =", body)
        tx = [t for _, t in self.texts_by_fill()]
        for s in ("x", "y", "O", "1"):
            self.assertIn(s, tx)

    def test_initial_state_is_f_then_g_finished(self):
        # 最初は f→g が 2 段とも終わった状態で、g→f の最終像が薄く残っている
        self.assertIn("on", self.page.locator("#bfg").get_attribute("class") or "")
        self.check_done("fg")

    def test_both_orders_step_by_step(self):
        for order in ("gf", "fg"):
            with self.subTest(order=order):
                name, M, p1, p2, (s1, s2), comp, btn = ORDERS[order]
                o = OTHER[order]
                self.choose(order)
                self.assertIn("on", self.page.locator(btn).get_attribute("class") or "")
                fr = self.frame()
                # 0 段：P と相手の最終像だけ。表現行列・最終像の表示は出ている
                d = self.dots(fr)
                self.assertDot(d["black"][0], P, "P の点")
                self.assertEqual((d["gray"], d["red"]), ([], []), "0 段で像が描かれている")
                self.assertDot(d["ghost"][0], ORDERS[o][3], "もう一方の最終像の点")
                self.assertEqual(self.segs(), ([], []), "0 段で線が描かれている")
                self.assertEqual(self.mat("#mat"), M)
                self.assertIn(f"表現行列 {name} =", self.text("#matname"))
                self.assertEqual(self.text("#fin"), f"最終像 {fmt(p2)}")
                # 1 段：途中の像まで
                self.step()
                d = self.dots(fr)
                self.assertEqual(len(d["gray"]), 1)
                self.assertDot(d["gray"][0], p1, "1 段目の像")
                self.assertEqual(d["red"], [], "1 段で最終像が描かれている")
                gray, red = self.segs()
                self.assertEqual((len(gray), len(red)), (1, 0))
                self.assertSeg(gray[0], fr, P, p1, "1 段目の線")
                tx = self.texts_by_fill()
                self.assertIn((GRAY, fmt(p1)), tx)
                self.assertIn((GRAY, f"1段目 {s1}"), tx)
                # 2 段：最終像まで
                self.step()
                self.check_done(order)
                self.assertEqual(self.text("#bstep"), "最初から")

    def test_final_images_differ_at_p(self):
        # 計画：P(2, 1) では最終像が (3, 1) と (-1, 3) で異なる。両方の順番の画面の最終像を読んで比べる
        got = {}
        for order in ("fg", "gf"):
            self.choose(order)
            self.step()
            self.step()
            got[order] = tuple(nums(self.text("#fin").split("最終像")[1]))
        self.assertEqual(got, {"fg": (3.0, 1.0), "gf": (-1.0, 3.0)})
        self.assertNotEqual(got["fg"], got["gf"])

    def test_restart_returns_to_p(self):
        self.click("#bstep")  # 「最初から」
        fr = self.frame()
        d = self.dots(fr)
        self.assertEqual((d["gray"], d["red"]), ([], []))
        self.assertEqual(self.segs(), ([], []))
        self.assertEqual(self.text("#bstep"), "1段すすめる")
        self.step()
        self.step()
        self.check_done("fg")


if __name__ == "__main__":
    unittest.main()
