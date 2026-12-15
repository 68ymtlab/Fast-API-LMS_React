"""S41-1「2焦点からの距離の和は一定」：例題B.2 の楕円（焦点 (±2, 0)、距離の和 6、x²/9 + y²/5 = 1）。
P を楕円の上で動かしたときの PF'・PF・和と、描いた楕円・焦点・切片・2 本の線分を確かめる。
期待する値は、例題の数（c = 2、和 2a = 6）から Python で計算する。座標は、図の方眼（1 目盛 = 1）と軸から読む。

検査していないこと：
- 文字の位置そのもの（ラベルの置き場所は線と重ならないように図が選ぶので、レイアウトで変わる）。
  ただし焦点の名前と a=3 のラベルが、それぞれ正しい側（x > 0 か x < 0 か）にあることだけは確かめる。
- ドラッグ中の P が指のどの位置に対応するか（楕円の上のどの点を選ぶかは図の決め方。数学の誤りではない）。
  P がつねに楕円の上にあること、指と同じ象限にあること、軸の上を指したときに切片に来ることは確かめる。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

import sympy as sp

from harness import FigureCase, norm, num

# 例題B.2 の数
C = 2          # 焦点 (±2, 0)
SUM = 6        # 焦点からの距離の和 = 2a
A = Fraction(SUM, 2)                 # a = 3
B2 = A * A - C * C                   # b² = a² − c² = 5
B = math.sqrt(B2)

MUTATIONS = [
    ("焦点の位置を変える", "var A=3, B=Math.sqrt(5), C=2;", "var A=3, B=Math.sqrt(5), C=2.2;"),
    ("楕円の縦の半径を変える（描く楕円・P の位置）", "ey=Y(B*Math.sin(tt))", "ey=Y(A*Math.sin(tt))"),
    ("PF' の式の符号を変える", "var r1=Math.sqrt((px+C)*(px+C)+py*py);", "var r1=Math.sqrt((px-C)*(px-C)+py*py);"),
    ("和の表示を変える", "ds.textContent=(r1+r2).toFixed(2);", "ds.textContent=(r1+r1).toFixed(2);"),
    ("PF' の線分の始点を F にする", "s1.setAttribute('x1',X(-C));", "s1.setAttribute('x1',X(C));"),
    ("画面の楕円の式を変える", '<div class="eq">x²/9 + y²/5 = 1</div>', '<div class="eq">x²/9 + y²/4 = 1</div>'),
    ("焦点のラベルを変える", "txt2('F(2, 0)','c=2'", "txt2('F(3, 0)','c=2'"),
    ("b のラベルを変える", "txt('b=√5','#111',14)", "txt('b=√6','#111',14)"),
    ("見るポイントの 2a を 2c にする", "PF' + PF = 6（= 2a）のまま", "PF' + PF = 6（= 2c）のまま"),
    ("y 切片の点の位置を変える", "\'<circle cx=\"\'+X(0)+\'\" cy=\"\'+Y(B)+\'\" r=\"3.5\"", "\'<circle cx=\"\'+X(0)+\'\" cy=\"\'+Y(A)+\'\" r=\"3.5\""),
]

PX_TOL = 0.05  # 楕円の道は px を小数 2 桁で書く（0.005 px）。方眼の 1 目盛は約 30 px なので 0.05（単位）は十分にゆるく、誤りよりは十分に小さい


class S41(FigureCase):
    FID = "S41-1"

    # ---- 座標：方眼と軸から、SVG の座標 → 数学の座標 ----
    def frame(self):
        grid = self.lines("#grid line")
        vx = sorted(l["x1"] for l in grid if abs(l["x1"] - l["x2"]) < 1e-6)
        hy = sorted(l["y1"] for l in grid if abs(l["y1"] - l["y2"]) < 1e-6)
        ax = self.lines("#axes line")
        ox = [l["x1"] for l in ax if abs(l["x1"] - l["x2"]) < 1e-6][0]   # y 軸の x
        oy = [l["y1"] for l in ax if abs(l["y1"] - l["y2"]) < 1e-6][0]   # x 軸の y
        s = (vx[-1] - vx[0]) / (len(vx) - 1)
        return ox, oy, s, vx, hy

    def to_math(self, sx, sy):
        ox, oy, s, _, _ = self._frame
        return (sx - ox) / s, (oy - sy) / s

    def setUp(self):
        super().setUp()
        self._frame = self.frame()

    def state(self):
        """画面の PF'・PF・和、描いた P、2 本の線分（数学の座標）。"""
        d1, d2, ds = num(self.text("#d1")), num(self.text("#d2")), num(self.text("#ds"))
        p = self.attrs("#P", ["cx", "cy"])[0]
        P = self.to_math(p["cx"], p["cy"])
        segs = []
        for sel in ("#s1", "#s2"):
            l = self.lines(sel)[0]
            segs.append((self.to_math(l["x1"], l["y1"]), self.to_math(l["x2"], l["y2"])))
        return d1, d2, ds, P, segs

    def check_state(self, where: str):
        d1, d2, ds, P, (s1, s2) = self.state()
        x, y = P
        # P は楕円 x²/9 + y²/5 = 1 の上
        self.assertAlmostEqual(x * x / float(A * A) + y * y / float(B2), 1.0, delta=0.002, msg=f"{where}: P が楕円の上に無い {P}")
        # 焦点からの距離（教科書の点 F(2,0), F'(−2,0) から計算）
        want1, want2 = math.hypot(x + C, y), math.hypot(x - C, y)
        # 表示は小数 2 桁（誤差 0.005）。P の座標は px から読むので、そのぶんを少し足して 0.007
        self.assertClose(d1, want1, 0.007, f"{where}: PF'")
        self.assertClose(d2, want2, 0.007, f"{where}: PF")
        self.assertClose(ds, SUM, 0.005, f"{where}: PF' + PF")
        # 焦半径の公式 PF' = a + (c/a)x, PF = a − (c/a)x とも一致
        self.assertClose(d1, float(A) + C / float(A) * x, 0.007, f"{where}: PF' = a + ex")
        self.assertClose(d2, float(A) - C / float(A) * x, 0.007, f"{where}: PF = a − ex")
        # 描いた 2 本の線分：PF' の線分は F'(−2,0) から P、PF の線分は F(2,0) から P
        self.assertClose(s1[0], (-C, 0), 1e-6, f"{where}: PF' の線分の始点")
        self.assertClose(s2[0], (C, 0), 1e-6, f"{where}: PF の線分の始点")
        self.assertClose(s1[1], P, 1e-6, f"{where}: PF' の線分の終点")
        self.assertClose(s2[1], P, 1e-6, f"{where}: PF の線分の終点")
        return d1, d2, ds, P

    def point_page(self, mx, my):
        ox, oy, s, _, _ = self._frame
        return self.svg_to_page("#fig", ox + mx * s, oy - my * s)

    # ---- テスト ----
    def test_textbook_values(self):
        # 例題B.2：b = √(a² − c²) = √5、楕円の上の点はどこでも距離の和 6
        x, y, t = sp.symbols("x y t", real=True)
        a, c = sp.Integer(SUM) / 2, sp.Integer(C)
        b = sp.sqrt(a**2 - c**2)
        self.assertEqual(b, sp.sqrt(5))
        self.assertEqual((A, B2), (3, 5))
        px, py = a * sp.cos(t), b * sp.sin(t)
        self.assertEqual(sp.simplify(px**2 / 9 + py**2 / 5), 1)
        for tv in [k * sp.pi / 7 for k in range(14)]:
            s = sp.sqrt((px + c) ** 2 + py**2) + sp.sqrt((px - c) ** 2 + py**2)
            self.assertAlmostEqual(float(s.subs(t, tv)), SUM, places=9)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("2焦点からの距離の和は一定", body)
        self.assertIn("見るポイント：どこへ動かしても PF' + PF = 6（= 2a）のまま", body)
        self.assertIn("x²/9 + y²/5 = 1", body)
        labels = " ".join(self.svg_text("#fig"))
        for lab in ("F(2, 0)", "c=2", "F'(-2, 0)", "a=3", "b=√5", "PF'", "PF", "P"):
            self.assertIn(lab, labels)

    def test_grid_and_axes(self):
        ox, oy, s, vx, hy = self._frame
        # 方眼は −5 ≤ x ≤ 5、−4 ≤ y ≤ 4（1 目盛 = 1）。軸は 0 の線
        self.assertEqual(len(vx), 11)
        self.assertEqual(len(hy), 9)
        self.assertClose([b - a for a, b in zip(vx, vx[1:])], [s] * 10, 1e-6, "縦の方眼の間かく")
        self.assertClose([b - a for a, b in zip(hy, hy[1:])], [s] * 8, 1e-6, "横の方眼の間かく")
        self.assertAlmostEqual(vx[5], ox)
        self.assertAlmostEqual(hy[4], oy)

    def test_drawn_ellipse_is_x2_9_plus_y2_5(self):
        d = self.attrs("#ell", ["d"])[0]["d"]
        pts = [tuple(map(float, m)) for m in re.findall(r"[ML]\s*(-?[\d.]+)[ ,]+(-?[\d.]+)", d)]
        self.assertGreater(len(pts), 100)
        mp = [self.to_math(*p) for p in pts]
        for x, y in mp:
            self.assertAlmostEqual(x * x / 9 + y * y / 5, 1.0, delta=0.005, msg=f"楕円の道の点 {(x, y)}")
        # 切片：x 方向の端が ±3、y 方向の端が ±√5（一周していること）
        xs, ys = [p[0] for p in mp], [p[1] for p in mp]
        self.assertClose([max(xs), min(xs)], [3, -3], PX_TOL, "x 切片")
        self.assertClose([max(ys), min(ys)], [B, -B], PX_TOL, "y 切片")

    def test_foci_and_intercept_dots(self):
        cs = self.attrs("#dots circle", ["cx", "cy", "r"])
        big = sorted(self.to_math(c["cx"], c["cy"]) for c in cs if c["r"] >= 5)
        small = sorted(self.to_math(c["cx"], c["cy"]) for c in cs if c["r"] < 5)
        self.assertEqual(len(big), 2)
        self.assertClose([v for p in big for v in p], [-C, 0, C, 0], PX_TOL, "焦点の点")
        want = sorted([(-3, 0), (3, 0), (0, -B), (0, B)])
        self.assertEqual(len(small), 4)
        self.assertClose([v for p in small for v in p], [v for p in want for v in p], PX_TOL, "切片の点")

    def test_focus_and_a_labels_are_on_the_right_side(self):
        # 名前と点の対応（左右）だけを見る。F(2,0) と a=3 は x > 0 の側、F'(−2,0) は x < 0 の側
        texts = self.page.locator("#labs text").evaluate_all(
            "els => els.map(e => { const b = e.getBBox(); return [e.textContent, b.x + b.width / 2]; })")
        pos = {norm(t): self.to_math(cx, 0)[0] for t, cx in texts}
        f = [v for k, v in pos.items() if k.startswith("F(")][0]
        f2 = [v for k, v in pos.items() if k.startswith("F'(")][0]
        self.assertLess(abs(f - C), abs(f + C), "F(2, 0) の名前が F' の側にある")
        self.assertLess(abs(f2 + C), abs(f2 - C), "F'(−2, 0) の名前が F の側にある")
        self.assertGreater(pos["a=3"], 0)

    def test_initial_state(self):
        d1, d2, ds, P = self.check_state("最初")
        self.assertEqual(self.text("#ds"), "6.00")

    def test_drag_around_the_ellipse(self):
        # 指をいろいろな向きに置いて動かす（押した位置へ P が移る）
        start = self.point_page(*self.state()[3])
        for deg in (0, 30, 75, 90, 120, 180, 210, 270, 300, 345):
            r = 3.6
            mx, my = r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg))
            end = self.point_page(mx, my)
            self.drag(start, end)
            start = end
            with self.subTest(deg=deg):
                d1, d2, ds, P = self.check_state(f"{deg}°")
                # P は指と同じ象限（軸の上なら、その軸の上）
                for got, want in zip(P, (mx, my)):
                    if abs(want) > 1e-9:
                        self.assertGreater(got * want, -1e-9, f"P {P} が指 {(mx, my)} と逆の側")
                    else:
                        self.assertLess(abs(got), 0.02)

    def test_special_points(self):
        # x 軸の上：P = (±3, 0) で PF' と PF は 5 と 1。y 軸の上：P = (0, ±√5) で 3 と 3
        cases = [((4.2, 0), (3, 0), 5, 1), ((-4.2, 0), (-3, 0), 1, 5), ((0, 3.5), (0, B), 3, 3), ((0, -3.5), (0, -B), 3, 3)]
        for ptr, wantP, w1, w2 in cases:
            self.page.mouse.click(*self.point_page(*ptr))
            self.page.wait_for_timeout(self.SETTLE_MS)
            with self.subTest(ptr=ptr):
                d1, d2, ds, P = self.check_state(f"{ptr}")
                self.assertClose(P, wantP, 0.02, "特別な点の位置")
                self.assertClose([d1, d2, ds], [w1, w2, SUM], 0.005, "特別な点の距離")

    def test_reset_returns_to_the_first_state(self):
        first = self.state()
        self.page.mouse.click(*self.point_page(-1, -4))
        self.page.wait_for_timeout(self.SETTLE_MS)
        moved = self.state()
        self.assertGreater(abs(moved[3][0] - first[3][0]) + abs(moved[3][1] - first[3][1]), 0.5)
        self.click("#reset")
        again = self.check_state("はじめの位置へ")
        self.assertClose(again[3], first[3], 1e-6, "はじめの位置の P")
        self.assertClose(again[:3], first[:3], 1e-9, "はじめの位置の値")


if __name__ == "__main__":
    unittest.main()
