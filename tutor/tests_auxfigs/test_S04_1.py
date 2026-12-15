"""S04-1「a−b は BA」：位置ベクトル a = OA, b = OB の差 a−b が、B を始点・A を終点とする矢印 BA であること。
計画の最初の点は A(3, 1), B(1, 3)（教科書のこの節には具体的な数の例が無いので、計画の数を使う）。
期待する値は、テストが決めた A・B の座標から、教科書の式 a−b = (a1−b1, a2−b2) を Python で計算する。

描いた矢印は、方眼（灰色の線）の間隔を 1 として、軸の交点を原点にした座標に直して比べる（縮尺によらない）。
矢印の始点は線の始点、終点は先端の三角形の頂点（線は先端の手前で切ってあるので）。

検査していないこと：
- 方眼の目盛りの数：図に目盛りの数字が無い。方眼の間隔を 1 とみなして読む。
- ラベル「A」「B」「O」がそれぞれの点の近くにあること：ラベルの位置は線との重なりを避けて動くので、
  「a」「b」「a−b」「−b」は、色が矢印の色と同じで、自分の矢印から離れすぎていないことだけを確かめ、
  点のラベルは文字があることだけを確かめる。
- 経路（−b の後に a）の矢印の位置そのもの：主役の矢印から少しずらして描く決まりなので、
  向き・長さ（ベクトルとして）と、ずれが小さく横向きであることだけを確かめる。
- 色・線の太さ・破線の模様そのもの（要素を選ぶのにだけ色を使う）。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

from harness import FigureCase, norm, nums

START = ((3, 1), (1, 3))  # 計画の最初の点 A, B

CA, CB, CD = "#1a56b0", "#b03a0f", "#111"  # a（A の色）, b（B の色）, a−b の色：要素を選ぶのにだけ使う

MUTATIONS = [
    ("差の矢印の向きを A→B に逆にする", "s.push(arrow(b,a,CD,5,19,null,1));", "s.push(arrow(a,b,CD,5,19,null,1));"),
    ("a−b の成分の表示を b−a にする", "num(A.x-B.x)", "num(B.x-A.x)"),
    ("最初の点 A を変える", "var A={x:3,y:1}, B={x:1,y:3};", "var A={x:3,y:2}, B={x:1,y:3};"),
    ("−b の経路の矢印の向きを逆にする（b と同じ向き）", "dsub+=arrow(bo1,bo2,CB,2.2,11,\"2 4\",1);",
     "dsub+=arrow(bo2,bo1,CB,2.2,11,\"2 4\",1);"),
    ("差の矢印のラベルを b−a にする", 'putLabel("a−b",along', 'putLabel("b−a",along'),
    ("題の BA を AB にする", '<h1><b>a</b>−<b>b</b> は <span class="ar">BA</span></h1>',
     '<h1><b>a</b>−<b>b</b> は <span class="ar">AB</span></h1>'),
    ("b の成分の表示の順を入れ替える", '"("+num(B.x)+", "+num(B.y)+")"', '"("+num(B.y)+", "+num(B.x)+")"'),
    ("ドラッグで y の向きを逆に読む", "v=Math.round((CY-p[1])/S)", "v=Math.round((p[1]-CY)/S)"),
    ("ラベル a と b を入れ替える", 'putLabel("a",along(O,a,[sa,-sa],4)', 'putLabel("b",along(O,a,[sa,-sa],4)'),
    ("式の途中の引く数を a2 にする", 'num(A.y)+"−"+par(B.y)', 'num(A.y)+"−"+par(A.y)'),
]

TOL = 0.02  # SVG の座標は丸めていない（px の小数のまま）。方眼 1 目 ≒ 30px なので 0.02 目 ≒ 0.6px まで


def sub(p, q):
    return (p[0] - q[0], p[1] - q[1])


def seg_dist(p, a, b):
    """点 p と線分 ab の距離。"""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def parse_diff(s: str):
    """「(a1−b1, a2−b2) = (d1, d2)」を読む。負の引く数は括弧つき（例 1−(−3)）。"""
    left, right = norm(s).split("=")
    left = left.strip()
    m = re.fullmatch(r"\((-?\d+)-(\(-\d+\)|\d+), (-?\d+)-(\(-\d+\)|\d+)\)", left.replace(" ", "").replace(",", ", "))
    if not m:
        raise AssertionError(f"差の式の形が違う: {s!r}")
    a1, b1, a2, b2 = (int(g.strip("()")) for g in m.groups())
    return (a1, a2), (b1, b2), tuple(int(v) for v in nums(right))


class S04(FigureCase):
    FID = "S04-1"

    # ---- 読む ----
    def grid(self):
        """方眼：原点（軸の交点、SVG の座標）と 1 目の長さ（px）。"""
        ls = self.lines("#grid line")
        axes = [l for l in ls if l["stroke"] == "#8a8a8a"]
        vx = [l for l in axes if abs(l["x1"] - l["x2"]) < 1e-9][0]
        hy = [l for l in axes if abs(l["y1"] - l["y2"]) < 1e-9][0]
        xs = sorted({round(l["x1"], 6) for l in ls if l["stroke"] != "#8a8a8a" and abs(l["x1"] - l["x2"]) < 1e-9})
        steps = [b - a for a, b in zip(xs, xs[1:])]
        self.assertGreater(len(steps), 5)
        unit = sorted(steps)[len(steps) // 2]
        self.assertLess(max(steps) - min(steps), 1e-6, "方眼の間隔がそろっていない")
        return (vx["x1"], hy["y1"]), unit

    def to_math(self, p):
        (ox, oy), u = self.g
        return ((p[0] - ox) / u, -(p[1] - oy) / u)

    def arrows(self, group):
        """group の中の矢印：色 → (始点, 先端)（方眼の座標）。"""
        ls = self.attrs(f"{group} line", ["x1", "y1", "x2", "y2", "stroke"])
        ps = self.attrs(f"{group} polygon", ["points", "fill"])
        out = {}
        for l in ls:
            heads = [p for p in ps if p["fill"] == l["stroke"]]
            self.assertEqual(len(heads), 1, f"{group} の {l['stroke']} の矢印の先が 1 つでない")
            tip = [float(v) for v in str(heads[0]["points"]).split()[0].split(",")]
            self.assertNotIn(l["stroke"], out, f"{group} に同じ色の矢印が 2 本")
            out[l["stroke"]] = (self.to_math((l["x1"], l["y1"])), self.to_math(tip),
                                (l["x1"], l["y1"]), (tip[0], tip[1]))
        return out

    def points(self):
        cs = self.attrs("#main circle", ["cx", "cy", "r", "stroke", "fill"])
        O = [c for c in cs if c["fill"] == "#111" and c["r"] < 5]
        A = [c for c in cs if c["stroke"] == CA]
        B = [c for c in cs if c["stroke"] == CB]
        self.assertEqual((len(O), len(A), len(B)), (1, 1, 1), "点 O・A・B が 1 つずつでない")
        return {k: self.to_math((v[0]["cx"], v[0]["cy"])) for k, v in (("O", O), ("A", A), ("B", B))}

    def readout(self):
        a, b = tuple(int(v) for v in nums(self.text("#va"))), tuple(int(v) for v in nums(self.text("#vb")))
        return a, b, parse_diff(self.text("#vd"))

    def label_boxes(self):
        js = """els => els.map(e => { const b = e.getBBox(); return [e.textContent, b.x + b.width/2, b.y + b.height/2]; })"""
        return [(norm(t), x, y) for t, x, y in self.page.locator("#labs text").evaluate_all(js)]

    def label_colors(self):
        """ラベルの文字 → 色（fill）。同じ文字が 2 つあれば両方。"""
        out = {}
        js = """els => els.map(e => [e.textContent, e.getAttribute('fill')])"""
        for t, c in self.page.locator("#labs text").evaluate_all(js):
            out.setdefault(norm(t), []).append(c)
        return out

    # ---- まとめて確かめる ----
    def check_state(self, A, B, path_shown=True):
        """A・B（方眼の座標）のときの、表示と描いた矢印のすべて。"""
        self.g = self.grid()
        a, b = A, B
        d = (A[0] - B[0], A[1] - B[1])  # 教科書の式 a−b = (a1−b1, a2−b2)
        # 表示
        sa, sb, (ea, eb, sd) = self.readout()
        self.assertEqual(sa, a, "a の成分の表示")
        self.assertEqual(sb, b, "b の成分の表示")
        self.assertEqual((ea, eb), (a, b), "a−b の式の途中（a1−b1, a2−b2）の数")
        self.assertEqual(sd, d, "a−b の成分の表示")
        # 点
        pts = self.points()
        self.assertClose(pts["O"], (0, 0), TOL, "点 O が軸の交点にない")
        self.assertClose(pts["A"], a, TOL, "点 A の位置")
        self.assertClose(pts["B"], b, TOL, "点 B の位置")
        # 主役の矢印：a は O→A、b は O→B、a−b は B→A（引く方が始点）
        m = self.arrows("#main")
        if a != (0, 0):
            self.assertClose(m[CA][0] + m[CA][1], (0, 0) + a, TOL, "a の矢印（O→A）")
        if b != (0, 0):
            self.assertClose(m[CB][0] + m[CB][1], (0, 0) + b, TOL, "b の矢印（O→B）")
        if d != (0, 0):
            self.assertIn(CD, m, "a−b の矢印が無い")
            self.assertClose(m[CD][0], b, TOL, "a−b の矢印の始点が B でない")
            self.assertClose(m[CD][1], a, TOL, "a−b の矢印の終点が A でない")
            # 描いた a−b ＝ 描いた a − 描いた b（ベクトルとして）
            self.assertClose(sub(m[CD][1], m[CD][0]), d, TOL, "描いた a−b のベクトル")
        else:
            self.assertNotIn(CD, m, "A = B なのに a−b の矢印がある")
            self.assertIn("a-b = 0", [t for t, _, _ in self.label_boxes()], "A = B のとき a−b = 0 の表示")
        # 経路：B から −b（= BO）、O から a。−b は b と長さが等しく向きが逆
        op = self.page.locator("#dots").evaluate("e => getComputedStyle(e).opacity")
        self.assertEqual(float(op), 1.0 if path_shown else 0.0, "経路の見える・隠れる")
        p = self.arrows("#dots")
        if b != (0, 0):
            nb = sub(p[CB][1], p[CB][0])
            self.assertClose(nb, (-b[0], -b[1]), TOL, "−b の矢印が b と逆向き・同じ長さでない")
            # −b の矢印は B から O へ（主役の b の矢印を横に少しずらしただけ）
            shift = sub(p[CB][0], b)
            self.assertLess(math.hypot(*shift), 0.5, "−b の矢印の始点が B から離れすぎ")
            self.assertLess(abs(shift[0] * b[0] + shift[1] * b[1]) / math.hypot(*b), TOL, "−b のずれが横向きでない")
        if a != (0, 0):
            pa = sub(p[CA][1], p[CA][0])
            self.assertClose(pa, a, TOL, "経路の a の矢印")
            shift = sub(p[CA][0], (0, 0))
            self.assertLess(math.hypot(*shift), 0.5, "経路の a の矢印の始点が O から離れすぎ")
            self.assertLess(abs(shift[0] * a[0] + shift[1] * a[1]) / math.hypot(*a), TOL, "経路の a のずれが横向きでない")
        if a != (0, 0) and b != (0, 0):
            # −b の後に a で、a−b と同じだけ動く
            self.assertClose((nb[0] + pa[0], nb[1] + pa[1]), d, 2 * TOL, "−b の後に a が a−b にならない")
        # ラベル：どの矢印に一番近いか
        labs = self.label_boxes()
        names = [t for t, _, _ in labs]
        for want in ("A", "B", "O"):
            self.assertIn(want, names, f"点のラベル {want}")
        segs = {}
        if a != (0, 0):
            segs["a"] = (m[CA][2], m[CA][3])
        if b != (0, 0):
            segs["b"] = (m[CB][2], m[CB][3])
        if d != (0, 0):
            segs["a-b"] = (m[CD][2], m[CD][3])
        if path_shown and b != (0, 0):
            segs["-b"] = (p[CB][2], p[CB][3])
        zero = {"a"} if a == (0, 0) else set()
        zero |= {"b", "-b"} if b == (0, 0) else set()  # 零ベクトルは矢印を描かない（ラベルの位置は問わない）
        skip = {"A", "B", "O", "a-b = 0"} | zero
        # ラベルは重なりを避けて動くので、「一番近い矢印」では比べない（a と a−b が近い配置で、正しい図でも入れ替わる）。
        # 確かめるのは：ラベルの色がその矢印の色と同じ（a は A の色、b と −b は B の色、a−b は黒）で、
        # 自分の矢印から方眼 1.5 目より離れていないこと。
        color_of = {"a": CA, "b": CB, "-b": CB, "a-b": CD}
        colors = self.label_colors()
        unit = self.g[1]
        for t, x, y in labs:
            if t in skip:
                continue
            self.assertIn(t, segs, f"思わぬラベル {t!r}（または矢印が無いのにラベルがある）")
            self.assertEqual(colors[t], [color_of[t]], f"ラベル {t!r} の色が、その矢印の色でない")
            self.assertLess(seg_dist((x, y), *segs[t]) / unit, 1.5, f"ラベル {t!r} が自分の矢印から離れすぎ")
        self.assertEqual(sorted(n for n in names if n not in skip), sorted(segs),
                         "矢印のラベルが足りない・多い")

    # ---- テスト ----
    def test_formula_used_by_the_test(self):
        # テストの期待値の式（a−b = a + (−b)）を、分数で確かめる
        for A, B in (START, ((-4, 2), (3, -1))):
            a, b = [tuple(map(Fraction, v)) for v in (A, B)]
            minus_b = (-b[0], -b[1])
            self.assertEqual((a[0] + minus_b[0], a[1] + minus_b[1]), (A[0] - B[0], A[1] - B[1]))

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("a-b は BA", self.text("h1"))
        self.assertIn("B から A へ向く矢印が a-b", body)
        self.assertIn("a = OA =", body)
        self.assertIn("b = OB =", body)
        self.assertIn("a-b = BA =", body)
        labels = self.svg_text("#grid")
        self.assertEqual(sorted(labels), ["x", "y"])

    def test_start_state(self):
        A, B = START
        self.check_state(A, B)
        # 計画の例：a−b = (3−1, 1−3) = (2, −2)
        self.assertEqual(self.text("#vd"), "(3-1, 1-3) = (2, -2)")

    def test_many_positions(self):
        cases = [((-4, 2), (3, -1)), ((0, -3), (2, 5)), ((5, -5), (-5, 5)), ((-2, -3), (-2, -3)),
                 ((1, 2), (0, 0)), ((2, 4), (1, 2)), ((-1, 4), (-3, -2)), ((0, 0), (4, 1))]
        for A, B in cases:
            self.page.evaluate("([a, b]) => window.__set(a[0], a[1], b[0], b[1])", [list(A), list(B)])
            with self.subTest(A=A, B=B):
                self.check_state(A, B)

    def grid_point_on_page(self, u, v):
        (ox, oy), s = self.grid()
        return self.svg_to_page("#fig", ox + u * s, oy - v * s)

    def test_drag_points(self):
        A, B = START
        for who, target in (("A", (-4, 2)), ("B", (2, -3)), ("A", (5, 5)), ("B", (-1, 4)), ("A", (-1, 4))):
            cur = A if who == "A" else B
            self.drag(self.grid_point_on_page(*cur), self.grid_point_on_page(*target), steps=10)
            if who == "A":
                A = target
            else:
                B = target
            with self.subTest(who=who, A=A, B=B):
                self.check_state(A, B)

    def test_toggle_path(self):
        A, B = START
        self.assertIn("隠す", self.text("#tog"))
        self.click("#tog", wait_ms=500)
        self.assertIn("見る", self.text("#tog"))
        self.check_state(A, B, path_shown=False)
        self.assertNotIn("-b", [t for t, _, _ in self.label_boxes()])
        self.click("#tog", wait_ms=500)
        self.check_state(A, B, path_shown=True)
        self.assertIn("-b", [t for t, _, _ in self.label_boxes()])


if __name__ == "__main__":
    unittest.main()
