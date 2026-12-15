"""S11-1「回転 Rθ で点はどこへ」：教科書の例題2.7 の回転の表現行列 Rθ = (cosθ −sinθ; sinθ cosθ) と、
本文の例（θ = 60° で点 (2, 2) の像）。θ を 0°〜180° で動かしたときの像 Q、表現行列、像の座標、描いた点・矢印・円・弧を確かめる。
期待する値は、点 (2, 2) と角 θ から Python（sympy・math）で計算する。

検査していないこと：
- 弧の近くの「θ」の文字の位置と、θ < 25° で消えること（位置だけの話で、数学の値ではない）。
- 「Q」の文字の位置（点 Q の近くに置くだけ。点 Q そのものの位置は検査する）。
- 「60°へ」のボタンの動きの途中（アニメーション中の値）。動き終わった状態だけを確かめる。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

P = sp.Matrix([2, 2])  # 本文の例の点
SPECIAL = (0, 30, 45, 60, 90, 120, 135, 150, 180)  # 厳密な値（√ を使った形）で表示する角
OTHER = (1, 17, 44, 59, 61, 77, 100, 128, 163, 179)  # 小数で表示する角


def R(deg):
    t = sp.rad(deg)
    return sp.Matrix([[sp.cos(t), -sp.sin(t)], [sp.sin(t), sp.cos(t)]])


def image(deg):
    return R(deg) * P


def exact(s: str):
    """画面の厳密な表示（例：「−√3/2」「1+√3」「2√2」）を sympy の式に。読めなければ None。"""
    s = norm(s).replace(" ", "")
    s = re.sub(r"(\d)√(\d+)", r"\1*sqrt(\2)", s)
    s = re.sub(r"√(\d+)", r"sqrt(\1)", s)
    try:
        return sp.sympify(s)
    except (sp.SympifyError, SyntaxError, TypeError):
        return None


def pair(s: str):
    """「(a, b)」の形の文字列を 2 つの式に。"""
    m = re.search(r"\(([^,()]+),([^,()]+)\)", norm(s))
    if not m:
        return None
    return exact(m.group(1)), exact(m.group(2))


MUTATIONS = [
    ("固定点 P を変える", "var px = 2, py = 2;", "var px = 2, py = 1;"),
    ("回転の向きを逆にする（u の式の符号）", "var u = px * c - py * s, v = px * s + py * c;",
     "var u = px * c + py * s, v = px * s + py * c;"),
    ("θ = 60° の像の厳密な表示を入れ替える", '60: "(1−√3, 1+√3)"', '60: "(1+√3, 1−√3)"'),
    ("θ = 120° の像の厳密な表示を変える", '120: "(−1−√3, √3−1)"', '120: "(−1+√3, √3−1)"'),
    ("sin 30° の厳密な表示を変える", '30: "1/2"', '30: "√3/2"'),
    ("cos 135° の符号を変える", '135: "−√2/2"', '135: "√2/2"'),
    ("行列の (1,2) 成分の符号を変える", "m12.textContent = num(-s);", "m12.textContent = num(s);"),
    ("見るポイントの像を入れ替える", "が (1−√3, 1+√3) へ", "が (1+√3, 1−√3) へ"),
    ("円の半径を変える", 'setAttribute("r", U * Math.sqrt(8))', 'setAttribute("r", U * Math.sqrt(6))'),
    ("半径の表示を変える", '<text id="lr" font-size="13" fill="#c00000">半径 2√2</text>',
     '<text id="lr" font-size="13" fill="#c00000">半径 2√3</text>'),
    ("回転の弧の向きを逆にする", '" 0 " + (deg > 180 ? 1 : 0) + " 0 "', '" 0 " + (deg > 180 ? 1 : 0) + " 1 "'),
    ("x 軸の目盛りの数を変える", 'txt(X(k), Y(0) + 16, String(k), "middle");', 'txt(X(k), Y(0) + 16, String(-k), "middle");'),
]


class S11(FigureCase):
    FID = "S11-1"

    # ---- 読む ----
    def frame(self):
        """描いた座標の原点と 1 目盛りの長さ（方眼の線の間隔と、座標軸の交点から。縮尺によらない比べ方のため）。"""
        grid = self.lines("#grid line")
        xs = sorted({round(g["x1"], 3) for g in grid if abs(g["x1"] - g["x2"]) < 1e-6})
        ys = sorted({round(g["y1"], 3) for g in grid if abs(g["y1"] - g["y2"]) < 1e-6})
        self.assertEqual((len(xs), len(ys)), (9, 9), "方眼は -4〜4 の 9 本ずつ")
        unit = (xs[-1] - xs[0]) / 8
        for a, b in zip(xs, xs[1:]):
            self.assertAlmostEqual(b - a, unit, delta=0.01)
        for a, b in zip(ys, ys[1:]):
            self.assertAlmostEqual(b - a, unit, delta=0.01)
        axes = self.lines("#axes line")
        vert = [l for l in axes if abs(l["dx"]) < 1e-6][0]
        horiz = [l for l in axes if abs(l["dy"]) < 1e-6][0]
        return vert["x1"], horiz["y1"], unit

    def to_math(self, fr, x, y):
        ox, oy, u = fr
        return (x - ox) / u, (oy - y) / u

    def state(self):
        """画面の θ、行列の 4 成分、像の座標（文字列）と、描いた Q（矢印の先と点）を数学の座標で。"""
        fr = self.frame()
        th = self.text("#th")
        mat = [self.text(f"#m{k}") for k in ("11", "12", "21", "22")]
        uv = self.text("#uv")
        vq = self.lines("#vq")[0]
        pq = self.attrs("#pq", ["cx", "cy"])[0]
        tip = self.to_math(fr, vq["x2"], vq["y2"])
        dot = self.to_math(fr, pq["cx"], pq["cy"])
        start = self.to_math(fr, vq["x1"], vq["y1"])
        return th, mat, uv, tip, dot, start, fr

    def check_drawing(self, deg, tip, dot, start):
        want = image(deg)
        w = (float(want[0]), float(want[1]))
        # 描いた座標は viewBox の小数のまま：誤差はほぼ 0。0.01 目盛りまで許す
        self.assertClose(start, (0, 0), 0.01, "Q の矢印の始点が原点")
        self.assertClose(tip, w, 0.01, "Q の矢印の先が Rθ(2,2)")
        self.assertClose(dot, w, 0.01, "点 Q が Rθ(2,2)")
        self.assertAlmostEqual(math.hypot(*dot), math.sqrt(8), delta=0.01, msg="原点から Q までの距離が 2√2")

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う値そのものを確かめる：θ = 60° で (2,2) の像は (1−√3, 1+√3)、距離は 2√2 のまま
        self.assertEqual(sp.simplify(image(60) - sp.Matrix([1 - sp.sqrt(3), 1 + sp.sqrt(3)])), sp.zeros(2, 1))
        for deg in SPECIAL + OTHER:
            self.assertEqual(sp.simplify(image(deg).norm() - 2 * sp.sqrt(2)), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("回転 Rθ で点はどこへ", body)
        lp = self.text(".point")
        self.assertIn("θ = 60°", lp)
        pts = re.findall(r"\([^()]+\)", lp)
        self.assertEqual(len(pts), 2, lp)
        self.assertEqual(pair(pts[0]), (2, 2), "見るポイントの点")
        got = pair(pts[1])
        self.assertIsNotNone(got, lp)
        self.assertEqual([sp.simplify(g - w) for g, w in zip(got, image(60))], [0, 0], "見るポイントの像")
        # 行列の文字の形：cos θ, −sin θ / sin θ, cos θ（例題2.7）
        cells = [norm(c) for c in self.page.locator(".mat > .par").first.locator(".grid2 > span").all_inner_texts()]
        self.assertEqual(cells, ["cos θ", "-sin θ", "sin θ", "cos θ"])
        labels = self.svg_text("#fig")
        self.assertIn("P(2, 2)", labels)
        rad = [l for l in labels if l.startswith("半径")]
        self.assertEqual(len(rad), 1, labels)
        self.assertEqual(sp.simplify(exact(rad[0].replace("半径", "")) - P.norm()), 0, "半径の表示が |OP|")

    def test_grid_axes_point_p_and_circle(self):
        fr = self.frame()
        ox, oy, u = fr
        # 目盛りの数が、その位置の座標と合う（x 軸は数の中央、y 軸は数の行。半目盛り以内）
        ticks = self.attrs("#axes text", ["x", "y", "text-anchor"])
        texts = self.page.locator("#axes text").all_text_contents()
        xt = {norm(t): d for t, d in zip(texts, ticks) if d.get("text-anchor") == "middle"}
        yt = {norm(t): d for t, d in zip(texts, ticks) if d.get("text-anchor") == "end" and norm(t) not in ("x",)}
        self.assertEqual(set(xt), {"-4", "-2", "2", "4"})
        self.assertEqual(set(yt), {"-4", "-2", "2", "4"})
        for k, d in xt.items():
            self.assertAlmostEqual((d["x"] - ox) / u, float(k), delta=0.5, msg=f"x 軸の目盛り {k}")
        for k, d in yt.items():
            self.assertAlmostEqual((oy - d["y"]) / u, float(k), delta=0.5, msg=f"y 軸の目盛り {k}")
        # 点 P と OP の矢印が (2, 2)
        pp = self.attrs("#pp", ["cx", "cy"])[0]
        vp = self.lines("#vp")[0]
        self.assertClose(self.to_math(fr, pp["cx"], pp["cy"]), (2, 2), 0.01, "点 P")
        self.assertClose(self.to_math(fr, vp["x1"], vp["y1"]), (0, 0), 0.01, "OP の始点")
        self.assertClose(self.to_math(fr, vp["x2"], vp["y2"]), (2, 2), 0.01, "OP の先")
        # 円：中心が原点、半径が 2√2
        c = self.attrs("#circ", ["cx", "cy", "r"])[0]
        self.assertClose(self.to_math(fr, c["cx"], c["cy"]), (0, 0), 0.01, "円の中心")
        self.assertAlmostEqual(c["r"] / u, math.sqrt(8), delta=0.01, msg="円の半径 2√2")

    def test_initial_state_is_60_degrees_exact(self):
        th, mat, uv, tip, dot, start, fr = self.state()
        self.assertEqual(th, "θ = 60°")
        want = R(60)
        got = [exact(m) for m in mat]
        self.assertNotIn(None, got, mat)
        self.assertEqual([sp.simplify(g - w) for g, w in zip(got, list(want))], [0, 0, 0, 0], f"R60 の表示 {mat}")
        self.assertIn("(u, v) =", uv)
        g = pair(uv.split("=")[1])
        self.assertIsNotNone(g, uv)
        self.assertEqual([sp.simplify(a - b) for a, b in zip(g, image(60))], [0, 0], f"像の表示 {uv}")
        self.check_drawing(60, tip, dot, start)

    def test_special_angles_show_exact_values(self):
        for deg in SPECIAL:
            self.set_range("#sl", deg)
            th, mat, uv, tip, dot, start, fr = self.state()
            with self.subTest(deg=deg):
                self.assertEqual(th, f"θ = {deg}°")
                got = [exact(m) for m in mat]
                self.assertNotIn(None, got, mat)
                self.assertEqual([sp.simplify(g - w) for g, w in zip(got, list(R(deg)))], [0, 0, 0, 0], f"Rθ の表示 {mat}")
                g = pair(uv.split("=")[1])
                self.assertIsNotNone(g, uv)
                self.assertNotIn(None, g, uv)
                self.assertEqual([sp.simplify(a - b) for a, b in zip(g, image(deg))], [0, 0], f"像の表示 {uv}")
                self.check_drawing(deg, tip, dot, start)

    def test_other_angles_show_decimals(self):
        for deg in OTHER:
            self.set_range("#sl", deg)
            th, mat, uv, tip, dot, start, fr = self.state()
            with self.subTest(deg=deg):
                self.assertEqual(th, f"θ = {deg}°")
                # 小数 2 桁の表示：丸めの幅 0.005 に、計算の誤差を少し足して 0.006
                self.assertClose([nums(m)[0] for m in mat], [float(v) for v in R(deg)], 0.006, "Rθ の表示")
                u, v = nums(uv.split("=")[1])
                w = image(deg)
                self.assertClose((u, v), (float(w[0]), float(w[1])), 0.006, "像の表示")
                # 画面の (u, v) から求めた距離も 2√2（丸め 0.005 ずつ → u²+v² の誤差は 2·3·0.005 程度、0.04 まで）
                self.assertAlmostEqual(u * u + v * v, 8, delta=0.04)
                self.check_drawing(deg, tip, dot, start)

    def test_arc_goes_from_p_to_q_counterclockwise(self):
        for deg in (30, 60, 100, 170):
            self.set_range("#sl", deg)
            fr = self.frame()
            d = self.page.locator("#arc").get_attribute("d")
            v = nums(d)
            with self.subTest(deg=deg):
                self.assertEqual(len(v), 9, d)
                x0, y0, rx, ry, rot, large, sweep, x1, y1 = v
                a = self.to_math(fr, x0, y0)
                b = self.to_math(fr, x1, y1)
                # 始点は OP の向き（45°）、終点は OQ の向き（45° + θ）
                self.assertAlmostEqual(math.degrees(math.atan2(a[1], a[0])), 45, delta=0.1)
                self.assertAlmostEqual(math.degrees(math.atan2(b[1], b[0])) % 360, (45 + deg) % 360, delta=0.1)
                self.assertAlmostEqual(math.hypot(*a), math.hypot(*b), delta=0.01)
                # SVG の画面は y が下向き：sweep 0 が数学の正の向き（反時計回り）。θ ≤ 180° なので小さい方の弧
                self.assertEqual((large, sweep), (0, 0), f"弧の向き {d}")

    def test_button_returns_to_60(self):
        self.set_range("#sl", 137)
        self.click("#bt", wait_ms=900)
        th, mat, uv, tip, dot, start, fr = self.state()
        self.assertEqual(th, "θ = 60°")
        self.assertEqual(self.page.locator("#sl").input_value(), "60")
        g = pair(uv.split("=")[1])
        self.assertIsNotNone(g, uv)
        self.assertEqual([sp.simplify(a - b) for a, b in zip(g, image(60))], [0, 0], f"像の表示 {uv}")
        self.check_drawing(60, tip, dot, start)


if __name__ == "__main__":
    unittest.main()
