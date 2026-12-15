"""S37-1「2本のベクトルが張る平面」：教科書の例の 𝕒₁ = (1, −1, 0), 𝕒₂ = (0, 1, −1), 𝕒₃ = (−1, 0, 1) と平面 x₁ + x₂ + x₃ = 0。
スライダーの c₁, c₂ で c₁𝕒₁ + c₂𝕒₂ の点（緑）を動かす 3D の図。期待する値は、この 3 本のベクトルから Python で計算する。

描いたものの確かめ方：図は 3D の点を 2D に線形に写して描く（原点は原点に写る）。描いた座標軸 x₁, x₂, x₃ の矢印
（長さ 3、ラベルで見分ける）から写し方 P（2×3）を読み、描いた 𝕒₁・𝕒₂・𝕒₃・点線の矢印・緑の点・通った跡・板の角が
「教科書のベクトルから計算した 3D の点を P で写した位置」にあるかを比べる（縮尺・視点によらない）。
さらに「真横から見る」と斜めの 2 つの視点の位置から 3D の点を復元し、平面の上にあること・座標そのものを確かめる。

検査していないこと：
- 板が半透明であること、色、ラベルの置き場所（重ならないように動く）、矢じりの形：数学の内容ではない／レイアウトで変わる。
- 板と座標軸の前後（手前は実線、奥は破線）の描き分け：見た目の工夫で、数・位置の誤りではない。
- ドラッグで回す量・向き（どれだけ回るか）：決まった値が無い。回したあとも描いたものが正しいことだけを確かめる。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm

A1 = sp.Matrix([1, -1, 0])  # 教科書の例の 𝕒₁
A2 = sp.Matrix([0, 1, -1])  # 𝕒₂
A3 = sp.Matrix([-1, 0, 1])  # 𝕒₃
NORMAL = sp.Matrix([1, 1, 1])  # 平面 x₁ + x₂ + x₃ = 0 の法線
AXIS_LEN = 3  # 計画：各軸 −3〜3

MUTATIONS = [
    ("𝕒₁ の第 3 成分を変える", "var a1=[1,-1,0],", "var a1=[1,-1,1],"),
    ("𝕒₃ の成分を変える", "a3=[-1,0,1];", "a3=[-1,1,1];"),
    ("緑の点の第 2 成分の式の符号を変える", "var sum=[c1*a1[0]+c2*a2[0], c1*a1[1]+c2*a2[1],",
     "var sum=[c1*a1[0]+c2*a2[0], c1*a1[1]-c2*a2[1],"),
    ("通った跡の点の式を変える", "var p=[c1*a1[0]+c2*a2[0]", "var p=[c1*a1[0]+c2*a2[1]"),
    ("x₁ + x₂ + x₃ の表示の式を変える", "+f2(sum[0]+sum[1]+sum[2])+", "+f2(sum[0]+sum[1]-sum[2])+"),
    ("c₁𝕒₁ の点線の矢印を c₂𝕒₁ にする", "var p1=[c1*a1[0],c1*a1[1],c1*a1[2]];", "var p1=[c2*a1[0],c2*a1[1],c2*a1[2]];"),
    ("c₁ の表示に c₂ を出す", 'l1.textContent="c₁ = "+f2(c1);', 'l1.textContent="c₁ = "+f2(c2);'),
    ("真横の視点を平面からずらす", "Math.atan(-(Math.cos(AZE)+Math.sin(AZE)))", "Math.atan(-(Math.cos(AZE)-Math.sin(AZE)))"),
    ("平面の式の表示を変える", '"灰色の板 = 平面 x₁ + x₂ + x₃ = 0";', '"灰色の板 = 平面 x₁ + x₂ + x₃ = 1";'),
    ("𝕒₃ の注記の符号を変える", "₁ − <span", "₁ + <span"),
    # この壊し方では角は平面の上のまま（s𝕒₁ + t𝕒₂ の t を縮めるだけ）。誤りになるのは「行き先はいつも板の上」：
    # c₁ = −2, c₂ = 2 の緑の点が、描いた板の外に出る
    ("板の角の 1 つを内側へ縮める（行き先が板の外に出る）", "[[-T,-T],[T,-T],[T,T],[-T,T]]", "[[-T,-T],[T,-T],[T,T],[-T,T*0.5]]"),
    ("板を平面 x₁ + x₂ + x₃ = 0 の外へずらす", "q[0]*a1[2]+q[1]*a2[2]];});", "q[0]*a1[2]+q[1]*a2[2]+0.4];});"),
]

BLUE, RED, GRAY, GREEN = "#1240c8", "#c02020", "#777", "#138a3c"
# 線の端は丸めずに描くので 0.05 px、丸の中心・板の角は toFixed(1)（誤差 0.05）なので 0.06 px
TOL_LINE, TOL_ROUNDED = 0.05, 0.06


def point(c1, c2):
    return c1 * A1 + c2 * A2


def fl(v):
    return [float(t) for t in v]


def cross2(u, v):
    return u[0] * v[1] - u[1] * v[0]


def inside(p, poly):
    """点 p が多角形 poly の内側にあるか（半直線が辺を横切る回数。凸でなくてもよい）。"""
    x, y = p
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


class S37(FigureCase):
    FID = "S37-1"

    # ---- 読む ----
    def origin(self):
        o = self.attrs("#scene circle[r='3']", ["cx", "cy"])
        self.assertEqual(len(o), 1, "原点の点が 1 つでない")
        return o[0]["cx"], o[0]["cy"]

    def projection(self):
        """描いた座標軸から写し方 P を読む。戻り値：(原点, P の列 3 本)。列は (軸の先端 − 原点) / 3（SVG の単位）。"""
        ox, oy = self.origin()
        axes = [l for l in self.lines("#scene line") if l["stroke"] in ("#999", "#333")]
        self.assertEqual(len(axes), 6, "座標軸の半分の線が 6 本でない")
        for l in axes:
            self.assertClose([l["x1"], l["y1"]], [ox, oy], TOL_ROUNDED, "座標軸が原点から出ていない")
        ends = [(l["x2"], l["y2"]) for l in axes]
        labels = self.page.locator("#scene text").evaluate_all(
            "els => els.map(e => [e.textContent, +e.getAttribute('x'), +e.getAttribute('y'), +e.getAttribute('font-size')])")
        cols = []
        for k in (1, 2, 3):
            lab = [t for t in labels if t[0] == f"x{k}"]
            self.assertEqual(len(lab), 1, f"軸のラベル x{k} が 1 つでない")
            _, lx, ly, fs = lab[0]
            ly -= fs * 0.33  # 文字の基準線 → 文字の中ほど
            d = sorted((math.hypot(ex - lx, ey - ly), (ex, ey)) for ex, ey in ends)
            self.assertLess(d[0][0], 35, f"x{k} のラベルの近くに軸の先端が無い")
            self.assertGreater(d[1][0], d[0][0] + 10, f"x{k} のラベルがどの軸の先端か決まらない")
            ex, ey = d[0][1]
            col = ((ex - ox) / AXIS_LEN, (ey - oy) / AXIS_LEN)
            # 反対向きの半分（−3 の端）もある
            self.assertTrue(any(math.hypot(x - (ox - 3 * col[0]), y - (oy - 3 * col[1])) < TOL_LINE for x, y in ends),
                            f"x{k} 軸の負の側が原点について反対にない")
            cols.append(col)
        return (ox, oy), cols

    @staticmethod
    def apply(O, P, v):
        v = fl(v)
        return (O[0] + sum(P[i][0] * v[i] for i in range(3)), O[1] + sum(P[i][1] * v[i] for i in range(3)))

    def readout(self):
        """画面の c₁, c₂、緑の点の座標、x₁ + x₂ + x₃ の値。"""
        c1 = float(re.search(r"c₁ = (\S+)", self.text("#l1")).group(1))
        c2 = float(re.search(r"c₂ = (\S+)", self.text("#l2")).group(1))
        v = self.text("#vals")
        m = re.search(r"c₁𝕒₁ \+ c₂𝕒₂ = \(([^)]*)\)", v)
        self.assertIsNotNone(m, f"緑の点の座標の行が読めない: {v!r}")
        xyz = [float(t) for t in m.group(1).split(",")]
        s = re.search(r"x₁ \+ x₂ \+ x₃ = (\S+?)（", v)
        self.assertIsNotNone(s, f"x₁ + x₂ + x₃ の行が読めない: {v!r}")
        return c1, c2, xyz, float(s.group(1))

    def green(self):
        g = self.attrs(f"#scene circle[r='8'][stroke='{GREEN}']", ["cx", "cy"])
        self.assertEqual(len(g), 1, "緑の丸が 1 つでない")
        return g[0]["cx"], g[0]["cy"]

    def solid(self, color):
        ls = [l for l in self.lines("#scene line") if l["stroke"] == color and l["stroke-dasharray"] is None]
        self.assertEqual(len(ls), 1, f"{color} の実線の矢印が 1 本でない")
        return ls[0]

    def dashed(self, color):
        return [l for l in self.lines("#scene line") if l["stroke"] == color and l["stroke-dasharray"] is not None]

    def trail(self):
        return [(d["cx"], d["cy"]) for d in self.attrs("#scene circle[r='2.8']", ["cx", "cy"])]

    def corners(self):
        pts = self.attrs("#scene polygon", ["points"])
        self.assertEqual(len(pts), 1, "板が 1 枚でない")
        return [tuple(float(t) for t in p.split(",")) for p in pts[0]["points"].split()]

    def set_c(self, c1, c2):
        self.set_range("#s1", c1)
        self.set_range("#s2", c2)

    def toggle_side(self):
        self.click("#fig", wait_ms=1200)  # 900 ms かけて回る

    def check_drawing(self, c1, c2, where):
        """今の視点で、描いた矢印・緑の点が教科書のベクトルを写した位置にある。"""
        O, P = self.projection()
        for name, color, v in (("𝕒₁", BLUE, A1), ("𝕒₂", RED, A2), ("𝕒₃", GRAY, A3)):
            l = self.solid(color)
            self.assertClose([l["x1"], l["y1"]], O, TOL_LINE, f"{where}: {name} が原点から出ていない")
            self.assertClose([l["x2"], l["y2"]], self.apply(O, P, v), TOL_LINE, f"{where}: 描いた {name} の先端")
        self.assertClose(self.green(), self.apply(O, P, point(c1, c2)), TOL_ROUNDED, f"{where}: 緑の点の位置")
        blue_d, red_d = self.dashed(BLUE), self.dashed(RED)
        p1 = self.apply(O, P, c1 * A1)
        if abs(c1) > 0.05:
            self.assertEqual(len(blue_d), 1, f"{where}: c₁𝕒₁ の点線が無い")
            self.assertClose([blue_d[0]["x1"], blue_d[0]["y1"], blue_d[0]["x2"], blue_d[0]["y2"]], [*O, *p1], TOL_LINE,
                             f"{where}: c₁𝕒₁ の点線（原点 → c₁𝕒₁）")
        if abs(c2) > 0.05:
            self.assertEqual(len(red_d), 1, f"{where}: c₂𝕒₂ の点線が無い")
            self.assertClose([red_d[0]["x1"], red_d[0]["y1"], red_d[0]["x2"], red_d[0]["y2"]],
                             [*p1, *self.apply(O, P, point(c1, c2))], TOL_LINE, f"{where}: c₂𝕒₂ の点線（c₁𝕒₁ → 和）")
        return O, P

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う関係そのものを、教科書のベクトルから確かめる
        self.assertEqual(A1 + A2 + A3, sp.zeros(3, 1))
        self.assertEqual(A3, -A1 - A2)
        for v in (A1, A2, A3):
            self.assertEqual(NORMAL.dot(v), 0)
        c1, c2 = sp.symbols("c1 c2")
        self.assertEqual(sp.simplify(point(c1, c2) - sp.Matrix([c1, -c1 + c2, -c2])), sp.zeros(3, 1))
        self.assertEqual(sp.Matrix.hstack(A1, A2).rank(), 2)  # 2 本は平行でない：張るのは平面

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("2本のベクトルが張る平面", self.text("h1"))
        self.assertIn("見るポイント：係数を変えても、行き先はこの平面から出られない（原点を通る平面）", body)
        self.assertEqual(self.text("#note"), "灰色の板 = 平面 x₁ + x₂ + x₃ = 0")
        self.assertIn("𝕒₃ = -𝕒₁ - 𝕒₂", body)
        labels = self.svg_text("#fig")
        for s in ("𝕒1", "𝕒2", "𝕒3", "x1", "x2", "x3"):
            self.assertEqual(labels.count(s), 1, f"ラベル {s}")

    def test_initial_state_is_c1_1_c2_0(self):
        c1, c2, xyz, s = self.readout()
        self.assertEqual((c1, c2), (1.0, 0.0))
        self.assertClose(xyz, fl(point(1, 0)), 0.006, "最初の緑の点")
        self.check_drawing(1, 0, "最初")

    def test_readouts_match_c1a1_plus_c2a2(self):
        # スライダーは 0.05 刻み：教科書の式の値は小数 2 桁で割り切れるので、表示の丸め 0.005 だけ見込む
        for c1, c2 in [(-2, -2), (-2, 2), (2, -2), (2, 2), (0, 0), (0.35, -1.65), (-1.15, 0.8), (1.5, 1.5), (0, -0.45)]:
            self.set_c(c1, c2)
            with self.subTest(c1=c1, c2=c2):
                g1, g2, xyz, s = self.readout()
                self.assertClose([g1, g2], [c1, c2], 0.006, "c₁, c₂ の表示")
                self.assertClose(xyz, [c1, -c1 + c2, -c2], 0.006, "緑の点の座標 (c₁, −c₁+c₂, −c₂)")
                self.assertClose(xyz, fl(point(c1, c2)), 0.006, "緑の点の座標 = c₁𝕒₁ + c₂𝕒₂")
                self.assertClose(s, float(NORMAL.dot(point(c1, c2))), 0.006, "x₁ + x₂ + x₃ の表示")
                self.assertEqual(norm(self.text("#vals")).count("（いつも板の上）"), 1)

    def test_drawn_arrows_and_point_match_the_vectors(self):
        for c1, c2 in [(1, 0), (-2, 2), (2, 2), (0.6, -1.3), (-1.75, -0.5)]:
            self.set_c(c1, c2)
            with self.subTest(c1=c1, c2=c2):
                self.check_drawing(c1, c2, f"c=({c1},{c2})")

    def test_still_right_after_rotating_by_drag(self):
        self.set_c(-0.8, 1.4)
        cx, cy = self.svg_to_page("#fig", 180, 163)
        self.drag((cx, cy), (cx + 70, cy - 40))
        self.assertEqual(self.text("#note"), "灰色の板 = 平面 x₁ + x₂ + x₃ = 0", "ドラッグで真横の表示になった")
        O, P = self.check_drawing(-0.8, 1.4, "回したあと")
        self.set_c(1.9, -0.3)
        self.check_drawing(1.9, -0.3, "回してからスライダー")

    def test_side_view_shows_the_plane_as_one_line(self):
        self.set_c(1.2, -0.7)
        self.toggle_side()
        self.assertEqual(self.text("#note"), "真横から見た図：灰色の板 x₁ + x₂ + x₃ = 0 は1本の線に見える")
        O, P = self.check_drawing(1.2, -0.7, "真横")
        d1 = self.apply((0, 0), P, A1)
        u = (d1[0] / math.hypot(*d1), d1[1] / math.hypot(*d1))
        # 平面の上の点はすべて、原点を通る 𝕒₁ の向きの 1 本の直線の上に描かれる（直線からの距離 0.3 px 以内）
        for c1, c2 in [(1.2, -0.7), (-2, 2), (2, 2), (-1.35, -1.9)]:
            self.set_c(c1, c2)
            gx, gy = self.green()
            with self.subTest(c1=c1, c2=c2):
                self.assertLess(abs(cross2(u, (gx - O[0], gy - O[1]))), 0.3, "緑の点が板の線から外れる")
        for name, v in (("𝕒₂", A2), ("𝕒₃", A3)):
            d = self.apply((0, 0), P, v)
            self.assertLess(abs(cross2(u, d)), 0.3, f"真横から見て {name} が板の線から外れる")
        for x, y in self.corners():
            self.assertLess(abs(cross2(u, (x - O[0], y - O[1]))), 0.3, "板の角が 1 本の線に並ばない")
        for x, y in self.trail():
            self.assertLess(abs(cross2(u, (x - O[0], y - O[1]))), 0.3, "通った跡が板の線から外れる")
        # 平面の外の点（法線の向き）は線の上に来ない：本当に平面を真横から見ている
        dn = self.apply((0, 0), P, NORMAL)
        self.assertGreater(abs(cross2(u, dn)), 20, "法線の向きも同じ線に乗る（つぶれた写し方）")
        # もう一度タップで斜めにもどる
        self.toggle_side()
        self.assertEqual(self.text("#note"), "灰色の板 = 平面 x₁ + x₂ + x₃ = 0")
        O2, P2 = self.check_drawing(-1.35, -1.9, "斜めにもどったあと")
        self.assertGreater(abs(cross2(self.apply((0, 0), P2, A1), self.apply((0, 0), P2, A2))), 100, "斜めの図で板がつぶれている")

    def test_two_views_recover_the_3d_points(self):
        # 斜めと真横の 2 つの写し方で同じ点の位置を読み、3D の点を復元する（4 つの式に 3 つの未知数：最小二乗）
        c1, c2 = -1.6, 0.45
        self.set_c(c1, c2)
        O1, P1 = self.projection()
        g1, k1, t1 = self.green(), self.corners(), self.trail()
        self.toggle_side()
        O2, P2 = self.projection()
        g2, k2, t2 = self.green(), self.corners(), self.trail()
        M = sp.Matrix([[P1[i][0] for i in range(3)], [P1[i][1] for i in range(3)],
                       [P2[i][0] for i in range(3)], [P2[i][1] for i in range(3)]])
        self.assertEqual(M.rank(), 3, "2 つの視点で 3D が決まらない")
        pinv = (M.T * M).inv() * M.T

        def recover(q1, q2):
            b = sp.Matrix([q1[0] - O1[0], q1[1] - O1[1], q2[0] - O2[0], q2[1] - O2[1]])
            return fl(pinv * b)

        # 丸めは 0.05 px、1 単位は 20 px 以上なので、3D では 0.02 まで
        self.assertClose(recover(g1, g2), fl(point(c1, c2)), 0.02, "緑の点の 3D の位置")
        self.assertEqual(len(k1), 4)
        for q1, q2 in zip(k1, k2):
            x = recover(q1, q2)
            self.assertLess(abs(sum(x)), 0.03, f"板の角 {x} が平面 x₁ + x₂ + x₃ = 0 の上にない")
        self.assertEqual(len(t1), len(t2))
        want = [point(1, 0), point(c1, 0), point(c1, c2)]  # 最初の点 → c₁ を動かした → c₂ を動かした
        self.assertEqual(len(t1), len(want), "通った跡の数")
        for q1, q2, w in zip(t1, t2, want):
            self.assertClose(recover(q1, q2), fl(w), 0.02, "通った跡の 3D の位置")

    def test_every_reachable_point_is_drawn_on_the_plate(self):
        # 画面は「いつも板の上」と言う：スライダーの両端・辺の中ほど・原点で、緑の点と通った跡が、描いた板（四角形）の内側にある。
        # 板の角は s𝕒₁ + t𝕒₂ の形で、原点について対称（板が片側だけ欠けていない）ことも、写し方 P で確かめる
        cases = [(-2, -2), (-2, 2), (2, -2), (2, 2), (-2, 0), (2, 0), (0, -2), (0, 2), (0, 0), (-1.95, 1.95)]

        def check(where):
            O, P = self.projection()
            k = self.corners()
            self.assertEqual(len(k), 4, "板の角が 4 つでない")
            # 板の角を 𝕒₁・𝕒₂ の係数 (s, t) に直す：角 − 原点 = s·P𝕒₁ + t·P𝕒₂（2 式 2 未知数）
            p1, p2 = self.apply((0, 0), P, A1), self.apply((0, 0), P, A2)
            det = cross2(p1, p2)
            self.assertGreater(abs(det), 100, "斜めの図で板がつぶれている")
            st = []
            for x, y in k:
                d = (x - O[0], y - O[1])
                st.append((cross2(d, p2) / det, cross2(p1, d) / det))
            # 向かい合う角は原点について対称（丸め 0.05 px、1 単位は 20 px 以上 → 係数で 0.02 まで）
            for (s1, t1), (s2, t2) in ((st[0], st[2]), (st[1], st[3])):
                self.assertClose([s1 + s2, t1 + t2], [0, 0], 0.02, f"{where}: 板が原点について対称でない {st}")
            for c1, c2 in cases:
                self.set_c(c1, c2)
                with self.subTest(where=where, c1=c1, c2=c2):
                    g = self.green()
                    self.assertClose(g, self.apply(O, P, point(c1, c2)), TOL_ROUNDED, "緑の点の位置")
                    self.assertTrue(inside(g, k), f"緑の点 c=({c1},{c2}) が描いた板の外にある")
            for q in self.trail():
                self.assertTrue(inside(q, k), "通った跡が描いた板の外にある")

        check("最初の視点")
        cx, cy = self.svg_to_page("#fig", 180, 163)
        self.drag((cx, cy), (cx + 60, cy - 30))
        self.assertEqual(self.text("#note"), "灰色の板 = 平面 x₁ + x₂ + x₃ = 0", "ドラッグで真横の表示になった")
        check("回したあと")

    def test_trail_marks_visited_points(self):
        visits = [(1, 0)]  # 最初の点も跡に残る
        for c1, c2 in [(1, 1.5), (-0.5, 1.5), (-0.5, -2), (2, -2)]:
            self.set_range("#s1", c1)
            visits.append((c1, visits[-1][1]))
            self.set_range("#s2", c2)
            visits.append((c1, c2))
        pts = [visits[0]] + [v for i, v in enumerate(visits[1:], 1) if v != visits[i - 1]]
        O, P = self.projection()
        tr = self.trail()
        self.assertEqual(len(tr), len(pts), "通った跡の数")
        for (x, y), (c1, c2) in zip(tr, pts):
            with self.subTest(c1=c1, c2=c2):
                self.assertClose([x, y], self.apply(O, P, point(c1, c2)), TOL_ROUNDED, "通った跡の位置")


if __name__ == "__main__":
    unittest.main()
