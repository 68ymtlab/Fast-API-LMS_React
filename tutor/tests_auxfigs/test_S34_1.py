"""S34-1「2枚の平面が交わると直線」：例題1.13 の 2 平面 x+y+z=6（青）、x−y+5z=4（赤）と、その交線
(x, y, z) = (5, 1, 0) + t(−3, 2, 1)。スライダーで t を動かすと交線上の点 P が動き、ボタンで平面を消せる。

期待する値は、2 平面の式（教科書の例の数）から sympy で交線を求めて計算する。
描いた図は、描いた座標軸（各軸 −3〜8：計画の数）から「3 次元の点 → 画面の点」の写し方を読み、
視点を回した 2 つの向きから見た位置を合わせて、描いた点・板の角・交線の端の 3 次元の座標を復元して確かめる
（図の JavaScript の射影の式は使わない。2 方向から見れば 3 次元の位置が決まる）。

検査していないこと：
- 平面が「半透明」であることや、前後の重なりの描き順：色・見た目の問題で、数学の値ではないため。
- 交線の線の太さ・色（2 枚とも表示のとき太い黒）：見た目の決まりで、数学の誤りにはならないため。
- 視点を回したときの回り方（どれだけ回るか）：決まった数学の値が無いため。回したあとも描いたものが正しい位置にあることは確かめる。
- 板の大きさ（交線に沿ってどこまで描くか）：計画に数が無く、どの大きさでも数学として正しいため。
"""
from __future__ import annotations

import math
import unittest
from fractions import Fraction

import sympy as sp

from harness import FigureCase, norm, nums

# 例題1.13 の 2 つの平面（法線と右辺）
N1, D1 = (1, 1, 1), 6     # x + y + z = 6（青）
N2, D2 = (1, -1, 5), 4    # x − y + 5z = 4（赤）
AX_LO, AX_HI = -3, 8      # 計画：各軸 −3〜8


def line_from_planes():
    """2 平面の連立から交線を求める（z = t とおく：教科書と同じ置き方）。戻り値：(t=0 の点, 方向)。"""
    x, y, z, t = sp.symbols("x y z t")
    sol = sp.solve([sp.Eq(sum(n * v for n, v in zip(N1, (x, y, z))), D1),
                    sp.Eq(sum(n * v for n, v in zip(N2, (x, y, z))), D2)], [x, y], dict=True)[0]
    pt = [sol[x].subs(z, t), sol[y].subs(z, t), t]
    p0 = tuple(int(c.subs(t, 0)) for c in pt)
    d = tuple(int(sp.diff(c, t)) for c in pt)
    return p0, d


P0, DIR = line_from_planes()


def L(t):
    """交線上の点 P(t)（分数で正確に）。"""
    t = Fraction(t)
    return tuple(Fraction(p) + Fraction(d) * t for p, d in zip(P0, DIR))


MUTATIONS = [
    ("赤の平面の z の係数を変える", "var N1=[1,1,1], D1=6, N2=[1,-1,5], D2=4;", "var N1=[1,1,1], D1=6, N2=[1,-1,4], D2=4;"),
    ("方向ベクトルの成分を変える", "var P0=[5,1,0], DIR=[-3,2,1];", "var P0=[5,1,0], DIR=[-3,2,2];"),
    ("点 P の t の符号を逆にする", "function L(t){return add(P0,mul(DIR,t));}", "function L(t){return add(P0,mul(DIR,-t));}"),
    ("青と赤の板を入れ替えて描く", "var HB=halves(N1), HR=halves(N2);", "var HB=halves(N2), HR=halves(N1);"),
    ("方向ベクトルの矢印を逆向きに描く", "s1=proj(L(1)), off=16;", "s1=proj(L(-1)), off=16;"),
    ("x 軸と y 軸の名前を入れ替える", ',"x"],[[0,AXLO,0],[0,AXHI,0],"y"]', ',"y"],[[0,AXLO,0],[0,AXHI,0],"x"]'),
    ("画面の赤の平面の式を変える", "x − y + 5z = 4<span", "x − y + 4z = 4<span"),
    ("画面の交線の式を変える", "(x, y, z) = (5, 1, 0) + t(−3, 2, 1)<br>", "(x, y, z) = (5, 1, 0) + t(−3, 1, 2)<br>"),
    ("矢印のラベルを変える", '"(−3, 2, 1)",{"font-size":14}', '"(3, 2, 1)",{"font-size":14}'),
]

BLUE, RED = "#1543c8", "#c01818"


def solve3(m, b):
    """3×3 の連立（クラメル）。"""
    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    out = []
    for j in range(3):
        mj = [[b[i] if k == j else m[i][k] for k in range(3)] for i in range(3)]
        out.append(det(mj) / d)
    return out


class S34(FigureCase):
    FID = "S34-1"

    # ---- 読む ----
    def frame(self):
        """描いた座標軸から、3 次元の点 → SVG の点 の写し方を読む。軸の名前（x・y・z の文字）が、どの線の + 側の端にあるかで軸を決める。
        戻り値：(原点の SVG 座標, {"x": 1 目盛りの SVG ベクトル, ...})。"""
        axes = [l for l in self.lines("#v line") if l["stroke"] == "#888"]
        self.assertEqual(len(axes), 3, "座標軸が 3 本無い")
        labels = {t["s"]: (t["x"], t["y"]) for t in self.page.locator("#v text").evaluate_all(
            "els => els.map(e => ({s: e.textContent, x: +e.getAttribute('x'), y: +e.getAttribute('y')}))")
            if t["s"] in ("x", "y", "z")}
        self.assertEqual(set(labels), {"x", "y", "z"}, "軸の名前が足りない")
        unit, origins = {}, []
        for a in axes:
            name = min(labels, key=lambda s: math.hypot(labels[s][0] - a["x2"], labels[s][1] - a["y2"]))
            self.assertNotIn(name, unit, "同じ名前の軸が 2 本")
            n = AX_HI - AX_LO
            unit[name] = ((a["x2"] - a["x1"]) / n, (a["y2"] - a["y1"]) / n)
            origins.append((a["x1"] - AX_LO * unit[name][0], a["y1"] - AX_LO * unit[name][1]))
        # 3 本の軸が同じ原点で交わる（読み方が合っていることの確かめ）
        for o in origins[1:]:
            self.assertClose(o, origins[0], 0.05, "軸の原点")
        return origins[0], unit

    @staticmethod
    def proj(fr, p):
        o, u = fr
        return (o[0] + sum(float(c) * u[k][0] for c, k in zip(p, "xyz")),
                o[1] + sum(float(c) * u[k][1] for c, k in zip(p, "xyz")))

    @staticmethod
    def unproj(views):
        """2 つ以上の視点 [(frame, 画面の点)] から 3 次元の点を最小二乗で復元する。戻り値：(点, 残差の最大)。"""
        rows, rhs = [], []
        for (o, u), q in views:
            for i in range(2):
                rows.append([u[k][i] for k in "xyz"])
                rhs.append(q[i] - o[i])
        ata = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
        atb = [sum(r[i] * b for r, b in zip(rows, rhs)) for i in range(3)]
        p = solve3(ata, atb)
        res = max(abs(sum(r[k] * p[k] for k in range(3)) - b) for r, b in zip(rows, rhs))
        return p, res

    def polygons(self, color):
        out = []
        for d in self.attrs("#v polygon", ["points", "fill", "fill-opacity"]):
            if d["fill"] == color and d["fill-opacity"] != "":
                pts = [tuple(float(v) for v in s.split(",")) for s in str(d["points"]).split()]
                out.append(pts)
        return out

    def drawn(self):
        """描いた P（黒い円）、(5,1,0) の印（白い円）、交線（太い線）、方向の矢印（線と先の三角）。"""
        cs = self.attrs("#v circle", ["cx", "cy", "fill"])
        p = [(c["cx"], c["cy"]) for c in cs if c["fill"] == "#111"]
        s0 = [(c["cx"], c["cy"]) for c in cs if c["fill"] == "#fff"]
        self.assertEqual((len(p), len(s0)), (1, 1), "P と (5,1,0) の印が 1 つずつ無い")
        ls = self.attrs("#v line", ["x1", "y1", "x2", "y2", "stroke", "stroke-width"])
        inter = [l for l in ls if l["stroke-width"] in (4.5, 3.0) and l["stroke"] != "#888"]
        arrow = [l for l in ls if l["stroke-width"] == 2.2]
        self.assertEqual((len(inter), len(arrow)), (1, 1), "交線と矢印の線が 1 本ずつ無い")
        heads = [d for d in self.attrs("#v polygon", ["points", "fill", "fill-opacity"]) if d["fill"] == "#111"]
        self.assertEqual(len(heads), 1, "矢印の先が無い")
        tip = tuple(float(v) for v in str(heads[0]["points"]).split()[0].split(","))
        return p[0], s0[0], inter[0], arrow[0], tip

    def readouts(self):
        pv = nums(self.text("#pv"))
        c1, c2 = nums(self.text("#c1"))[0], nums(self.text("#c2"))[0]
        tv = nums(self.text("#tv"))[0]
        return tv, pv, c1, c2

    def rotate(self):
        """図をドラッグして視点を回す。"""
        b = self.page.locator("#v").bounding_box()
        cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.drag((cx, cy), (cx + 70, cy + 35))

    # ---- 検査 ----
    def test_textbook_values(self):
        # 連立から求めた交線が教科書の (5,1,0) + t(−3,2,1) で、どの t でも両方の平面の式をみたす
        self.assertEqual((P0, DIR), ((5, 1, 0), (-3, 2, 1)))
        t = sp.symbols("t")
        pt = [p + d * t for p, d in zip(P0, DIR)]
        self.assertEqual(sp.expand(sum(n * c for n, c in zip(N1, pt))), D1)
        self.assertEqual(sp.expand(sum(n * c for n, c in zip(N2, pt))), D2)
        # 方向ベクトルは両方の法線に垂直
        self.assertEqual(sum(a * b for a, b in zip(N1, DIR)), 0)
        self.assertEqual(sum(a * b for a, b in zip(N2, DIR)), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("2枚の平面が交わると直線", self.text("h1"))
        self.assertIn("見るポイント：2枚の平面の交わりが、ちょうど1本の直線になる", body)
        info = self.text(".info")
        self.assertIn("x + y + z = 6", info)
        self.assertIn("x - y + 5z = 4", info)
        self.assertIn("(x, y, z) = (5, 1, 0) + t(-3, 2, 1)", info)
        self.assertIn("P(5 - 3t, 1 + 2t, t) =", info)
        # 平面の式が青→赤の順（ボタンの色と同じ順）
        self.assertLess(info.index("x + y + z = 6"), info.index("x - y + 5z = 4"))
        labels = self.svg_text("#v")
        self.assertIn("(-3, 2, 1)", labels, "方向ベクトルのラベル")
        self.assertIn("P(5, 1, 0)", labels, "t = 0 の P のラベル")
        self.assertIn("交線", labels)
        self.assertEqual(self.text("#bB"), "青の平面 ON")
        self.assertEqual(self.text("#bR"), "赤の平面 ON")

    def test_point_p_readout_over_t(self):
        for t in ("-2", "-1.7", "-1", "-0.3", "0", "0.1", "0.5", "1.2", "1.9", "2"):
            self.set_range("#t", t)
            tv, pv, c1, c2 = self.readouts()
            with self.subTest(t=t):
                want = [float(c) for c in L(t)]
                # 表示は小数 1 桁。t が 0.1 刻みなら P の成分も 0.1 の倍数で、丸めの誤差は浮動小数点の分だけ → 0.051
                self.assertClose([tv], [float(Fraction(t))], 0.051, "t の表示")
                self.assertClose(pv, want, 0.051, "P の座標")
                # P を平面の式に入れた値（どの t でも 6 と 4）
                self.assertClose([c1], [D1], 0.051, "x+y+z の値")
                self.assertClose([c2], [D2], 0.051, "x−y+5z の値")
                labels = self.svg_text("#v")
                if Fraction(t) == 0:
                    self.assertIn("P(5, 1, 0)", labels)
                else:
                    self.assertIn("P", labels)
                    self.assertNotIn("P(5, 1, 0)", labels, "t ≠ 0 なのに P(5,1,0) と書いてある")

    def test_drawn_point_and_arrow_on_the_line(self):
        fr = self.frame()
        for t in ("-2", "-0.8", "0", "1.3", "2"):
            self.set_range("#t", t)
            p, s0, inter, arrow, tip = self.drawn()
            with self.subTest(t=t):
                # 描いた P は、軸から決まる (5−3t, 1+2t, t) の位置（座標は SVG の単位。軸の線の値は丸めなし → 0.3）
                self.assertClose(p, self.proj(fr, L(t)), 0.3, "描いた P")
                # (5,1,0) の印
                self.assertClose(s0, self.proj(fr, P0), 0.3, "描いた (5,1,0)")
                # 交線の両端が、(5,1,0) を通り向き (−3,2,1) の直線の上（画面の外積で、長さで割って比べる）
                a, b = self.proj(fr, P0), self.proj(fr, L(1))
                ux, uy = b[0] - a[0], b[1] - a[1]
                for q in ((inter["x1"], inter["y1"]), (inter["x2"], inter["y2"])):
                    self.assertLess(abs((q[0] - a[0]) * uy - (q[1] - a[1]) * ux) / math.hypot(ux, uy), 0.3, "交線の端")
                # 方向の矢印：始点から先端までが、(−3,2,1) を写したベクトルと同じ（向き・長さとも。平行にずらしてあるだけ）
                self.assertClose((tip[0] - arrow["x1"], tip[1] - arrow["y1"]), (ux, uy), 0.4, "方向の矢印")

    def test_planes_and_line_in_3d_from_two_views(self):
        """2 つの視点で描いた板の角・交線の端・P を合わせて 3 次元の座標を復元し、平面の式をみたすか確かめる。"""
        self.set_range("#t", "1.4")
        views = []
        for k in range(2):
            if k:
                self.rotate()
            fr = self.frame()
            views.append((fr, self.polygons(BLUE), self.polygons(RED), self.drawn()))
        (f1, b1, r1, d1), (f2, b2, r2, d2) = views
        # 2 つの視点が十分ちがう（ちがわなければ復元できない）
        self.assertGreater(max(math.hypot(f1[1][k][0] - f2[1][k][0], f1[1][k][1] - f2[1][k][1]) for k in "xyz"), 1.0)

        def pt3(q1, q2):
            p, res = self.unproj([(f1, q1), (f2, q2)])
            return p, res

        # 板の角：点の文字は小数 1 桁（誤差 0.05）。縮尺は 1 目盛り 10 前後なので 3 次元では 0.02 程度 → 許容 0.05
        for color, polys1, polys2, (n, d) in ((BLUE, b1, b2, (N1, D1)), (RED, r1, r2, (N2, D2))):
            with self.subTest(color=color):
                self.assertEqual((len(polys1), len(polys2)), (2, 2), "板が 2 枚（交線の両側）ずつ無い")
                used = set()
                for poly in polys1:
                    # もう一方の視点の、同じ板（4 つの角がそろって 1 点に復元できるもの）を探す
                    best = min(((max(pt3(a, b)[1] for a, b in zip(poly, other)), j)
                                for j, other in enumerate(polys2) if len(other) == len(poly)))
                    self.assertLess(best[0], 0.3, "2 つの視点の板が対応しない")
                    used.add(best[1])
                    for a, b in zip(poly, polys2[best[1]]):
                        p, _ = pt3(a, b)
                        self.assertAlmostEqual(sum(c * v for c, v in zip(n, p)), d, delta=0.05 * sum(map(abs, n)),
                                               msg=f"板の角 {p} が平面 {n}·x = {d} の上に無い")
                self.assertEqual(used, {0, 1})
                # 2 枚の板は交線の両側（同じ平面の上で、交線をはさむ）：板の重心が平面のちがう側… ではなく、もう一方の平面の両側
                other_n, other_d = (N2, D2) if n == N1 else (N1, D1)
                sides = []
                for poly in polys1:
                    j = min(range(2), key=lambda j: max(pt3(a, b)[1] for a, b in zip(poly, polys2[j])))
                    cen = [sum(c) / len(poly) for c in zip(*[pt3(a, b)[0] for a, b in zip(poly, polys2[j])])]
                    sides.append(sum(c * v for c, v in zip(other_n, cen)) - other_d)
                self.assertLess(sides[0] * sides[1], 0, "板が交線の片側にしか無い")

        # 交線の両端：両方の平面の上
        i1, i2 = d1[2], d2[2]
        for q1, q2 in (((i1["x1"], i1["y1"]), (i2["x1"], i2["y1"])), ((i1["x2"], i1["y2"]), (i2["x2"], i2["y2"]))):
            p, res = pt3(q1, q2)
            self.assertLess(res, 0.3)
            self.assertAlmostEqual(sum(c * v for c, v in zip(N1, p)), D1, delta=0.05, msg=f"交線の端 {p}")
            self.assertAlmostEqual(sum(c * v for c, v in zip(N2, p)), D2, delta=0.1, msg=f"交線の端 {p}")
        # 描いた P を 3 次元に戻すと (5−3t, 1+2t, t)
        p, res = pt3(d1[0], d2[0])
        self.assertClose(p, [float(c) for c in L("1.4")], 0.05, "描いた P の 3 次元の位置")
        # 回したあとも、矢印は (−3,2,1) を写したもの
        a, b = self.proj(f2, P0), self.proj(f2, L(1))
        tip, arrow = d2[4], d2[3]
        self.assertClose((tip[0] - arrow["x1"], tip[1] - arrow["y1"]), (b[0] - a[0], b[1] - a[1]), 0.4, "回したあとの矢印")
        # 回しても表示の値は変わらない
        tv, pv, c1, c2 = self.readouts()
        self.assertClose(pv, [float(c) for c in L("1.4")], 0.051, "回したあとの P の座標")

    def test_toggle_planes(self):
        self.set_range("#t", "-1.5")
        before = self.readouts()
        self.click("#bB")
        self.assertEqual(self.text("#bB"), "青の平面 OFF")
        self.assertEqual((len(self.polygons(BLUE)), len(self.polygons(RED))), (0, 2), "青を消したのに青の板がある")
        self.click("#bR")
        self.assertEqual(self.text("#bR"), "赤の平面 OFF")
        self.assertEqual((len(self.polygons(BLUE)), len(self.polygons(RED))), (0, 0))
        self.click("#bB")
        self.assertEqual(self.text("#bB"), "青の平面 ON")
        self.assertEqual((len(self.polygons(BLUE)), len(self.polygons(RED))), (2, 0))
        # 消しても P と式の値は同じ、描いた P も交線の上のまま
        self.assertEqual(self.readouts(), before)
        fr = self.frame()
        p, s0, inter, arrow, tip = self.drawn()
        self.assertClose(p, self.proj(fr, L("-1.5")), 0.3, "描いた P")
        self.assertIn("(5, 1, 0)", self.svg_text("#v"), "|t| が大きいときの始点のラベル")


if __name__ == "__main__":
    unittest.main()
