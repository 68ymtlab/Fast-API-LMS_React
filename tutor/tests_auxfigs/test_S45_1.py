"""S45-1「固有値の符号で楕円か双曲線か」：曲線 λ1 X² + λ2 Y² = 16（λ2 = 8 は固定）を、スライダーの λ1（−4〜8、刻み 0.5）で描く。
λ1 = 2 のとき、例題B.5（A = (5 −3; −3 5)、固有値 2, 8、X²/8 + Y²/2 = 1）に一致する。
期待する値は、この行列と式から Python で計算する。描いた曲線は、方眼と軸から読んだ縮尺・原点で数学の座標に直して確かめる。

検査していないこと：
- 曲線の色・太さ・点線の見た目、形が変わるときの光る動き（アニメーション）：数学の値ではないため。
- 「Y軸との交点は動かない」の文字の置き場所：レイアウトであり、数学の内容ではないため（文字があることだけ確かめる）。
- 曲線の見えない部分（方眼の外 |X|,|Y| > 7）：clip で隠れるだけで、描いた点は式を満たすかを同じく確かめている。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction as F

import sympy as sp

from harness import FigureCase, norm

# 例題B.5 の数
A = sp.Matrix([[5, -3], [-3, 5]])
AT = sp.Matrix([[5, -3, 1], [-3, 5, -7], [1, -7, -3]])
L2 = 8   # λ2（固定）
R = 16   # 右辺：−|Ã|/|A|
L1S = [F(k, 2) for k in range(-8, 17)]  # スライダーの値 −4, −3.5, …, 8

MUTATIONS = [
    ("右辺の 16 を変える（曲線だけ変わる）", "var L2 = 8, R = 16;", "var L2 = 8, R = 18;"),
    ("楕円の X 方向の半径を変える", "var a = Math.sqrt(R/l1), b", "var a = Math.sqrt(R/L2), b"),
    ("双曲線の式を変える", "y = Math.sqrt((R - l1*x*x)/L2);", "y = Math.sqrt((R - 2*l1*x*x)/L2);"),
    ("λ1 = 0 を楕円と判定する", "if (l1 > 0){ type = 'e'; judge", "if (l1 >= 0){ type = 'e'; judge"),
    ("例題B.5 の注記の分母を変える", "'これが例題B.5 の X²/' + fmt(R/l1)", "'これが例題B.5 の X²/' + fmt(R/L2)"),
    ("画面の式の右辺を変える", "eq.textContent = lead + '8Y² = 16';", "eq.textContent = lead + '8Y² = 18';"),
    ("漸近線の傾きを変える", "var m = Math.sqrt(-l1/L2);", "var m = Math.sqrt(-l1/R);"),
    ("Y 軸との交点の印をずらす", "sy(c).toFixed(2)", "sy(c+0.5).toFixed(2)"),
    ("λ1 = 0 の平行直線の位置を変える", "out.push([[sx(-7), sy(c)], [sx(7), sy(c)]]);", "out.push([[sx(-7), sy(2*c)], [sx(7), sy(2*c)]]);"),
    ("スライダーの範囲を変える", 'min="-4" max="8"', 'min="-2" max="8"'),
]

# 描いた座標は小数 2 桁（px）、1 目盛 20px 前後 → 座標の誤差 0.0005 程度。
# λ1X² + 8Y² の誤差は |2λ1X|·0.0005 + |16Y|·0.0005 ≲ 0.03（|X| ≤ 7, |Y| ≤ 5.2）→ 許容 0.1
TOL_Q = 0.1
TOL_XY = 0.01  # 座標そのもの（0.0005 の丸めに余裕を見て）


def parse_d(d: str) -> list[tuple[float, float]]:
    toks = re.findall(r"[ML]\s*(\S+)\s+(\S+)", d)
    return [(float(a), float(b)) for a, b in toks]


def coef_of_x2(eq: str):
    """画面の式「cX² + 8Y² = 16」の c（無いときは 0）。"""
    eq = norm(eq)
    m = re.fullmatch(r"(?:(-?\d*(?:\.\d+)?)X² \+ )?8Y² = 16", eq)
    if not m:
        return None
    if m.group(1) is None and "X²" not in eq:
        return F(0)
    s = m.group(1)
    return F(1) if s == "" else (F(-1) if s == "-" else F(s))


class S45(FigureCase):
    FID = "S45-1"

    # ---- 読む ----
    def frame(self):
        """方眼と軸から、原点（px）と 1 目盛の長さ（px）。"""
        axes = self.lines("svg > g[stroke='#555555'] line")
        vx = [l["x1"] for l in axes if l["x1"] == l["x2"]]
        hy = [l["y1"] for l in axes if l["y1"] == l["y2"]]
        self.assertEqual((len(vx), len(hy)), (1, 1), "軸が 1 本ずつでない")
        grid = self.lines("#grid line")
        xs = sorted({round(l["x1"], 3) for l in grid if l["x1"] == l["x2"]})
        ys = sorted({round(l["y1"], 3) for l in grid if l["y1"] == l["y2"]})
        self.assertEqual((len(xs), len(ys)), (15, 15), "方眼が −7〜7 の 15 本ずつでない")
        gaps = [b - a for a, b in zip(xs, xs[1:])] + [b - a for a, b in zip(ys, ys[1:])]
        u = gaps[0]
        self.assertTrue(all(abs(g - u) < 1e-6 for g in gaps), "方眼の間隔がそろっていない")
        # 原点は方眼の真ん中（0 の線）
        self.assertAlmostEqual(xs[7], vx[0], places=6)
        self.assertAlmostEqual(ys[7], hy[0], places=6)
        return vx[0], hy[0], u

    def paths(self, sel: str):
        """sel の path ごとに、数学の座標の点の列と dasharray。"""
        ox, oy, u = self.frame()
        out = []
        for d in self.attrs(sel, ["d", "stroke-dasharray"]):
            self.assertNotIn("NaN", d["d"], f"{sel} の座標に NaN")
            pts = [((px - ox) / u, -(py - oy) / u) for px, py in parse_d(d["d"])]
            self.assertGreater(len(pts), 1)
            out.append((pts, d["stroke-dasharray"]))
        return out

    def state(self):
        return dict(eq=self.text("#eq"), judge=self.text("#judge"), note=self.text("#note"), l1v=self.text("#l1v"))

    # ---- テスト ----
    def test_textbook_values(self):
        # 例題B.5：固有値 2, 8、|A| = 16、|Ã| = −256、−|Ã|/|A| = 16 → 2X² + 8Y² = 16 → X²/8 + Y²/2 = 1
        self.assertEqual(sorted(A.eigenvals()), [2, 8])
        self.assertEqual(A.det(), 16)
        self.assertEqual(AT.det(), -256)
        self.assertEqual(-AT.det() / A.det(), R)
        self.assertEqual((F(R, 2), F(R, L2)), (8, 2))

    def test_static_text_and_slider(self):
        body = self.body_text()
        self.assertIn("固有値の符号で楕円か双曲線か", body)
        self.assertIn("見るポイント：固有値が両方正なら楕円、符号が違えば双曲線", body)
        self.assertRegex(body, r"λ\s*2 = 8 は固定")
        sl = self.attrs("#sl", ["min", "max", "step", "value"])[0]
        self.assertEqual((sl["min"], sl["max"], sl["step"], sl["value"]), (-4, 8, 0.5, 2), "スライダーの範囲・刻み・初期値")
        labels = self.svg_text("#fig")
        for s in ("X", "Y", "-5", "5", "Y軸との交点は動かない"):
            self.assertIn(s, labels)

    def test_axis_tick_labels_sit_on_plus_minus_five(self):
        # 目盛の「5」「−5」が方眼の ±5 の線の近く（レイアウトで少しずれても落ちないよう、許容は半目盛）
        ox, oy, u = self.frame()
        ticks = self.attrs("#axlab text", ["x", "y", "text-anchor"])
        texts = [norm(t) for t in self.page.locator("#axlab text").all_text_contents()]
        xt = [(norm_t, t) for norm_t, t in zip(texts, ticks) if t.get("text-anchor") == "middle"]
        yt = [(norm_t, t) for norm_t, t in zip(texts, ticks) if t.get("text-anchor") == "end"]
        self.assertEqual(sorted(s for s, _ in xt), ["-5", "5"])
        self.assertEqual(sorted(s for s, _ in yt), ["-5", "5"])
        for s, t in xt:
            self.assertLess(abs((t["x"] - ox) / u - float(s)), 0.5, f"X 軸の目盛 {s}")
        for s, t in yt:
            self.assertLess(abs(-(t["y"] - oy) / u - float(s)), 0.5, f"Y 軸の目盛 {s}")

    def test_initial_state_is_example_b5(self):
        st = self.state()
        self.assertEqual(st["l1v"], "2")
        self.assertEqual(coef_of_x2(st["eq"]), 2, st["eq"])
        self.assertIn("楕円", st["judge"])
        # 2X² + 8Y² = 16 を 16 で割った形
        self.assertEqual(norm(st["note"]).replace(" ", ""), f"これが例題B.5のX²/{R // 2}+Y²/{R // L2}=1")
        (pts, _), = self.paths("#curve path")
        # 楕円の半径：X 方向 √8、Y 方向 √2
        self.assertClose([max(abs(x) for x, _ in pts), max(abs(y) for _, y in pts)],
                         [math.sqrt(8), math.sqrt(2)], TOL_XY, "例題B.5 の楕円の半径")
        for x, y in pts:
            self.assertLess(abs(x * x / 8 + y * y / 2 - 1), TOL_Q / 16, f"X²/8 + Y²/2 = 1 から外れた点 ({x}, {y})")

    def test_texts_for_every_slider_value(self):
        for l1 in L1S:
            self.set_range("#sl", float(l1))
            st = self.state()
            with self.subTest(l1=float(l1)):
                self.assertEqual(F(st["l1v"].replace("−", "-")) if st["l1v"] else None, l1, "λ1 の表示")
                self.assertEqual(coef_of_x2(st["eq"]), l1, f"画面の式 {st['eq']!r}")
                j = st["judge"]
                if l1 > 0:
                    self.assertIn("両方正", j); self.assertIn("楕円", j); self.assertNotIn("双曲線", j)
                    self.assertIn("λ₁ > 0", j)
                elif l1 < 0:
                    self.assertIn("符号が違う", j); self.assertIn("双曲線", j); self.assertNotIn("楕円", j)
                    self.assertIn("λ₁ < 0", j)
                else:
                    self.assertIn("平行直線", j); self.assertNotIn("楕円", j); self.assertNotIn("双曲線", j)
                    self.assertIn("λ₁ = 0", j)
                if l1 != 0:
                    self.assertIn("λ₂ > 0", j)
                if l1 == 2:
                    self.assertIn("例題B.5", st["note"])
                else:
                    self.assertEqual(st["note"], "", "λ1 ≠ 2 で例題B.5 の注記が出た")

    def test_curve_satisfies_equation_and_has_the_right_shape(self):
        for l1 in L1S:
            self.set_range("#sl", float(l1))
            ps = self.paths("#curve path")
            asy = self.paths("#asy path") if self.page.locator("#asy path").count() else []
            with self.subTest(l1=float(l1)):
                for pts, _ in ps:
                    for x, y in pts:
                        self.assertLess(abs(float(l1) * x * x + L2 * y * y - R), TOL_Q,
                                        f"λ1X² + 8Y² = 16 を満たさない点 ({x:.3f}, {y:.3f})")
                if l1 > 0:
                    # 楕円：閉じた 1 本、X 方向の半径 √(16/λ1)、Y 方向の半径 √2
                    self.assertEqual(len(ps), 1, "楕円が 1 本の曲線でない")
                    pts = ps[0][0]
                    self.assertClose(pts[0], pts[-1], TOL_XY, "楕円が閉じていない")
                    self.assertClose([max(x for x, _ in pts), -min(x for x, _ in pts)],
                                     [math.sqrt(R / l1)] * 2, TOL_XY, "楕円の X 方向の半径")
                    self.assertClose([max(y for _, y in pts), -min(y for _, y in pts)],
                                     [math.sqrt(R / L2)] * 2, TOL_XY, "楕円の Y 方向の半径")
                    self.assertEqual(asy, [], "楕円なのに漸近線がある")
                elif l1 < 0:
                    # 双曲線：上下 2 本、どちらも X = −7〜7 を通り、Y = 0 をまたがない（|Y| ≥ √2）
                    self.assertEqual(len(ps), 2, "双曲線が 2 本でない")
                    signs = set()
                    for pts, _ in ps:
                        ys = [y for _, y in pts]
                        self.assertTrue(all(y > 0 for y in ys) or all(y < 0 for y in ys), "双曲線の枝が X 軸をまたいだ")
                        self.assertGreaterEqual(min(abs(y) for y in ys), math.sqrt(2) - TOL_XY)
                        self.assertClose([min(x for x, _ in pts), max(x for x, _ in pts)], [-7, 7], TOL_XY, "枝の X の範囲")
                        signs.add(ys[0] > 0)
                    self.assertEqual(signs, {True, False}, "上と下の枝がそろっていない")
                    # 漸近線 Y = ±√(−λ1/8) X
                    m = math.sqrt(-l1 / L2)
                    self.assertEqual(len(asy), 2, "漸近線が 2 本でない")
                    slopes = []
                    for pts, _ in asy:
                        (x0, y0), (x1, y1) = pts[0], pts[-1]
                        self.assertLess(abs(y0 * x1 - y1 * x0), TOL_Q, "漸近線が原点を通らない")
                        slopes.append((y1 - y0) / (x1 - x0))
                    self.assertClose(sorted(slopes), [-m, m], TOL_XY, "漸近線の傾き")
                else:
                    # 2 本の平行直線 Y = ±√2（X 軸に平行）
                    self.assertEqual(len(ps), 2, "λ1 = 0 で直線が 2 本でない")
                    ys = sorted(pts[0][1] for pts, _ in ps)
                    for pts, _ in ps:
                        self.assertLess(max(y for _, y in pts) - min(y for _, y in pts), TOL_XY, "直線が水平でない")
                    self.assertClose(ys, [-math.sqrt(2), math.sqrt(2)], TOL_XY, "平行直線の位置")
                    self.assertEqual(asy, [], "λ1 = 0 で漸近線がある")

    def test_y_axis_intersections_marked_at_plus_minus_root2(self):
        # X = 0 を代入すると 8Y² = 16 → Y = ±√2（λ1 によらない）
        for l1 in (F(-4), F(-1, 2), F(0), F(2), F(8)):
            self.set_range("#sl", float(l1))
            ox, oy, u = self.frame()
            cs = self.attrs("#marks circle", ["cx", "cy"])
            with self.subTest(l1=float(l1)):
                pts = sorted(((c["cx"] - ox) / u, -(c["cy"] - oy) / u) for c in cs)
                self.assertEqual(len(pts), 2)
                self.assertClose([p[0] for p in pts], [0, 0], TOL_XY, "交点の印の X")
                self.assertClose([p[1] for p in pts], [-math.sqrt(2), math.sqrt(2)], TOL_XY, "交点の印の Y")


if __name__ == "__main__":
    unittest.main()
