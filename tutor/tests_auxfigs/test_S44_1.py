"""S44-1「回すと xy の項が現れる」：教科書の例の楕円 X²/9 + Y²/4 = 1 を原点のまわりに θ 回す。
(x, y) = R(θ)(X, Y)（教科書の向き）なので、(X, Y) = R(−θ)(x, y) を代入した式が、回した楕円の方程式。
期待する値は、この楕円と回転の式から Python（sympy）で計算する。45° で 13x² − 10xy + 13y² = 72（教科書の式）になることも確かめる。

検査していないこと：
- 「長軸 6」「短軸 4」の文字が、どちらの軸の線のそばにあるか（文字の位置はレイアウトで変わるので検査しない。
  文字そのものと、描いた軸の線の長さ 6・4 は検査する）。
- xy の項の色（色そのものは検査しない。xy の項が強調用の要素 .xy の中にあることだけ確かめる）。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm

# 教科書の例：楕円 X²/9 + Y²/4 = 1、回転 (x, y) = R(θ)(X, Y)
XX, YY, x, y, t = sp.symbols("X Y x y t", real=True)
ELLIPSE = XX**2 / 9 + YY**2 / 4 - 1
SEMI_MAJOR, SEMI_MINOR = 3, 2  # 9 = 3²、4 = 2²（長軸 6、短軸 4）


def quad_form(deg):
    """θ = deg° 回した楕円を (x², xy, y² の係数) / 右辺 の形で（右辺 1 にそろえた値）。"""
    th = sp.rad(deg)
    sub = {XX: sp.cos(th) * x + sp.sin(th) * y, YY: -sp.sin(th) * x + sp.cos(th) * y}  # (X, Y) = R(−θ)(x, y)
    poly = sp.Poly(sp.expand(ELLIPSE.subs(sub)), x, y)
    rhs = -poly.coeff_monomial(1)
    return [float(poly.coeff_monomial(m) / rhs) for m in (x**2, x * y, y**2)]


def on_ellipse(deg, px, py):
    """点 (px, py)（単位は方眼の 1 目盛り）を R(−θ) で戻したときの X²/9 + Y²/4 − 1。"""
    th = math.radians(deg)
    X = math.cos(th) * px + math.sin(th) * py
    Y = -math.sin(th) * px + math.cos(th) * py
    return X**2 / 9 + Y**2 / 4 - 1


MUTATIONS = [
    ("楕円の短軸を変える（描く楕円だけ）", "var A=3, B=2;", "var A=3, B=2.5;"),
    ("回す向きを逆にする（描く楕円）", "p.push([px(c*X-s*Y), py(s*X+c*Y)]);", "p.push([px(c*X+s*Y), py(-s*X+c*Y)]);"),
    ("xy の係数の符号を変える", "b2=-10*s*c", "b2=10*s*c"),
    ("y² の係数の式を変える", "cc=4*s*s+9*c*c", "cc=9*s*s+4*c*c"),
    ("小さい角で xy の項を隠す", "Math.abs(b2)>0.005", "Math.abs(b2)>0.5"),
    ("両辺×2 の右辺を変える", "fmt(2*36)", "fmt(36)"),
    ("見るポイントの式の右辺を変える", "13x²−10xy+13y²=72", "13x²−10xy+13y²=36"),
    ("長軸のラベルの数を変える", "txt('長軸 6')", "txt('長軸 3')"),
    ("長軸の線の長さを変える", "var L1=[[px(-A*u.x),py(-A*u.y)],[px(A*u.x),py(A*u.y)]];",
     "var L1=[[px(-B*u.x),py(-B*u.y)],[px(B*u.x),py(B*u.y)]];"),
    ("θ=0 の楕円の位置を変える", "var e0=ellPts(0);", "var e0=ellPts(0.3);"),
]

EQ = re.compile(r"^(\d+(?:\.\d+)?)x²(?: ([+-]) (\d+(?:\.\d+)?)xy)? \+ (\d+(?:\.\d+)?)y² = (\d+(?:\.\d+)?)$")
ANGLES = (0, 1, 2, 10, 17, 30, 45, 60, 73, 89, 90)


class S44(FigureCase):
    FID = "S44-1"

    # ---- 読む ----
    def frame(self):
        """方眼から、原点（ページではなく viewBox の座標）と 1 目盛りの長さを読む。"""
        grid = self.lines('#fig line[stroke="#dcdcdc"]')
        xs = sorted({l["x1"] for l in grid if l["x1"] == l["x2"]})
        ys = sorted({l["y1"] for l in grid if l["y1"] == l["y2"]})
        steps = [b - a for a, b in zip(xs, xs[1:])] + [b - a for a, b in zip(ys, ys[1:])]
        self.assertEqual(len(xs), 11, "方眼の縦線は −5〜5 の 11 本")
        self.assertLess(max(steps) - min(steps), 1e-6, "方眼の間隔がそろっていない")
        axes = self.lines('#fig line[stroke="#111"][stroke-width="1.4"]')
        ox = [l["x1"] for l in axes if l["x1"] == l["x2"]][0]
        oy = [l["y1"] for l in axes if l["y1"] == l["y2"]][0]
        self.assertAlmostEqual(ox, xs[5], 6, "y 軸が方眼の真ん中（x = 0）に無い")
        self.assertAlmostEqual(oy, ys[5], 6, "x 軸が方眼の真ん中（y = 0）に無い")
        return ox, oy, steps[0]

    def curve(self, stroke):
        """色で選んだ path の点を、方眼の単位（上が正）で。"""
        ox, oy, s = self.frame()
        ds = [d["d"] for d in self.attrs("#fig path", ["d", "stroke"]) if d["stroke"] == stroke]
        self.assertEqual(len(ds), 1, f"{stroke} の曲線が 1 本でない")
        v = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", ds[0])]
        return [((v[i] - ox) / s, -(v[i + 1] - oy) / s) for i in range(0, len(v) - 1, 2)]

    def axis_lines(self):
        """長軸（実線）と短軸（破線）を、方眼の単位の端点で。"""
        ox, oy, s = self.frame()
        ls = self.lines('#fig line[stroke="#111"][stroke-width="1.2"]')
        self.assertEqual(len(ls), 2, "長軸・短軸の線が 2 本でない")
        conv = lambda l: (((l["x1"] - ox) / s, -(l["y1"] - oy) / s), ((l["x2"] - ox) / s, -(l["y2"] - oy) / s))
        solid = [conv(l) for l in ls if l["stroke-dasharray"] is None]
        dashed = [conv(l) for l in ls if l["stroke-dasharray"] is not None]
        self.assertEqual((len(solid), len(dashed)), (1, 1))
        return solid[0], dashed[0]

    def equation(self):
        """上の式を (x², xy, y² の係数, 右辺) で。xy の項が無ければ係数 0。"""
        m = EQ.match(self.text("#eq"))
        self.assertIsNotNone(m, f"式の形が読めない: {self.text('#eq')!r}")
        a, sg, b, c, d = m.groups()
        bxy = 0.0 if b is None else (float(b) if sg == "+" else -float(b))
        return float(a), bxy, float(c), float(d)

    # ---- 検査 ----
    def test_textbook_values(self):
        # 45° で、教科書の式 13x² − 10xy + 13y² = 72 と同じ（右辺 1 にそろえて比べる）
        self.assertEqual([sp.nsimplify(v) for v in quad_form(45)], [sp.Rational(13, 72), sp.Rational(-10, 72), sp.Rational(13, 72)])
        # 0° で xy の項なし：4x² + 9y² = 36
        self.assertEqual([sp.nsimplify(v) for v in quad_form(0)], [sp.Rational(4, 36), 0, sp.Rational(9, 36)])

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("回すと xy の項が現れる", body)
        # 見るポイントの式が、45° の式の両辺を 72 倍したもの
        m = re.search(r"45° で (\d+)x²-(\d+)xy\+(\d+)y²=(\d+)", self.text(".point"))
        self.assertIsNotNone(m, self.text(".point"))
        a, b, c, d = map(float, m.groups())
        self.assertClose([a / d, -b / d, c / d], quad_form(45), 1e-12, "見るポイントの式")
        self.assertEqual(d, 72)
        labels = self.svg_text("#fig")
        for lab in ("θ=0 の位置", "O", "x", "y"):
            self.assertIn(lab, labels)
        # 軸のラベルの数が、楕円の軸の長さ（教科書の 9 = 3²、4 = 2² から 2×3、2×2）
        self.assertIn(f"長軸 {2 * SEMI_MAJOR}", labels)
        self.assertIn(f"短軸 {2 * SEMI_MINOR}", labels)

    def test_initial_state_is_45_degrees_with_textbook_equation(self):
        self.assertEqual(self.page.locator("#sl").input_value(), "45")
        self.assertEqual(self.text("#th"), "45")
        a, b, c, d = self.equation()
        self.assertEqual(d, 36)
        # 表示は小数 2 桁に丸め：係数ごとに 0.005 まで
        self.assertClose([a, b, c], [36 * v for v in quad_form(45)], 0.0051, "45° の式")
        # 両辺×2 の行が教科書の式そのもの
        x2 = self.text("#x2")
        self.assertIn("両辺×2", x2)
        self.assertIn("13x² - 10xy + 13y² = 72", x2)
        self.assertIn("本文の式", x2)
        nums2 = re.match(r"両辺×2：(\d+)x² - (\d+)xy \+ (\d+)y² = (\d+)", x2)
        self.assertIsNotNone(nums2, x2)
        a2, b2, c2, d2 = map(float, nums2.groups())
        self.assertClose([a2 / d2, -b2 / d2, c2 / d2], quad_form(45), 1e-9, "両辺×2 の式")
        # xy の項は強調の要素の中
        self.assertIn("5xy", norm(self.page.locator("#eq .xy").inner_text()))

    def test_equation_at_many_angles(self):
        for deg in ANGLES:
            self.set_range("#sl", deg)
            with self.subTest(deg=deg):
                self.assertEqual(self.text("#th"), str(deg))
                a, b, c, d = self.equation()
                self.assertEqual(d, 36, "右辺")
                want = [d * v for v in quad_form(deg)]
                # 係数は小数 2 桁に丸め：0.005 まで
                self.assertClose([a, b, c], want, 0.0051, "式の係数")
                if deg in (0, 90):
                    self.assertNotIn("xy", self.text("#eq"), "xy の係数が 0 なのに xy の項がある")
                else:
                    self.assertEqual(self.page.locator("#eq .xy").count(), 1, "xy の項が強調の要素に無い")
                    self.assertIn("xy", norm(self.page.locator("#eq .xy").inner_text()))
                if deg == 0:
                    self.assertEqual(self.text("#eq"), "4x² + 9y² = 36")
                if deg != 45:
                    self.assertEqual(self.text("#x2"), "", "45° 以外で両辺×2 の行が出ている")

    def test_drawn_curve_is_rotated_ellipse(self):
        for deg in ANGLES:
            self.set_range("#sl", deg)
            pts = self.curve("#cc1b1b")
            with self.subTest(deg=deg):
                # 描いた点が、θ 回した楕円の上（座標は 0.01px に丸め：1 目盛り 30px 程度なので残差 0.002 まで）
                worst = max(abs(on_ellipse(deg, *p)) for p in pts)
                self.assertLess(worst, 0.002, f"描いた曲線が回した楕円からずれる（最大 {worst:.4f}）")
                # 楕円を一周している（点の向きのすき間が 10° 未満）
                angs = sorted(math.degrees(math.atan2(py, px)) % 360 for px, py in pts)
                gaps = [b - a for a, b in zip(angs, angs[1:])] + [angs[0] + 360 - angs[-1]]
                self.assertLess(max(gaps), 10, "楕円の一部しか描いていない")
                # 一番遠い点が長軸の向き（θ または θ+180°）、距離 3。一番近い点は距離 2
                far = max(pts, key=lambda p: math.hypot(*p))
                near = min(pts, key=lambda p: math.hypot(*p))
                self.assertClose(math.hypot(*far), SEMI_MAJOR, 0.01, "原点から最も遠い点")
                self.assertClose(math.hypot(*near), SEMI_MINOR, 0.01, "原点に最も近い点")
                da = (math.degrees(math.atan2(far[1], far[0])) - deg) % 180
                self.assertLess(min(da, 180 - da), 2, "長軸の向きが θ でない")

    def test_drawn_curve_satisfies_the_shown_equation(self):
        for deg in ANGLES:
            self.set_range("#sl", deg)
            a, b, c, d = self.equation()
            pts = self.curve("#cc1b1b")
            with self.subTest(deg=deg):
                # 係数の丸め 0.005 × (x² + |xy| + y²) ≤ 0.005 × 13.5、右辺 36 で割って 0.002、点の丸めを足して 0.003
                worst = max(abs((a * px * px + b * px * py + c * py * py) / d - 1) for px, py in pts)
                self.assertLess(worst, 0.003, f"描いた曲線が画面の式を満たさない（最大 {worst:.4f}）")

    def test_axis_lines_rotate_with_fixed_lengths(self):
        for deg in ANGLES:
            self.set_range("#sl", deg)
            (p1, p2), (q1, q2) = self.axis_lines()
            th = math.radians(deg)
            with self.subTest(deg=deg):
                # 長さ 6 と 4（座標は 0.01px に丸め）
                self.assertClose(math.dist(p1, p2), 2 * SEMI_MAJOR, 0.002, "長軸の長さ")
                self.assertClose(math.dist(q1, q2), 2 * SEMI_MINOR, 0.002, "短軸の長さ")
                # 中点が原点
                self.assertClose([(p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2], [0, 0], 0.002, "長軸の中点")
                self.assertClose([(q1[0] + q2[0]) / 2, (q1[1] + q2[1]) / 2], [0, 0], 0.002, "短軸の中点")
                # 長軸は θ の向き、短軸はそれに直交
                u = (math.cos(th), math.sin(th))
                d1 = (p2[0] - p1[0], p2[1] - p1[1])
                d2 = (q2[0] - q1[0], q2[1] - q1[1])
                self.assertLess(abs(d1[0] * u[1] - d1[1] * u[0]) / math.hypot(*d1), 1e-3, "長軸の向き")
                self.assertLess(abs(d2[0] * u[0] + d2[1] * u[1]) / math.hypot(*d2), 1e-3, "短軸が長軸に直交しない")
                # 軸の端が、描いた楕円と同じ楕円の上
                for e in (p1, p2, q1, q2):
                    self.assertLess(abs(on_ellipse(deg, *e)), 0.002, "軸の端が楕円の上に無い")

    def test_gray_ellipse_stays_at_theta_0(self):
        for deg in (0, 45, 90):
            self.set_range("#sl", deg)
            pts = self.curve("#b8b8b8")
            with self.subTest(deg=deg):
                self.assertLess(max(abs(on_ellipse(0, *p)) for p in pts), 0.002, "薄い楕円が θ=0 の位置に無い")
                far = max(pts, key=lambda p: math.hypot(*p))
                self.assertLess(abs(far[1]), 0.05, "薄い楕円の長軸が x 軸の上に無い")


if __name__ == "__main__":
    unittest.main()
