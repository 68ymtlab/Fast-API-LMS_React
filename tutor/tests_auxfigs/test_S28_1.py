"""S28-1「A^m で点はどこへ向かうか」：本文の例 A = (1 2; 2 1)、P = (1 -1; 1 1) で、x = (1, 0) の像 A^m x（m = 1〜5）。
期待する値は、この行列から Python（sympy）で A^m を計算して求める。本文の A^m の式（1/2 (3^m±(-1)^m …)）とも一致することを確かめる。

検査していないこと：
- 「m を増やすとスライドで連続的に寄っていく」見た目の印象そのもの（m は整数の 5 段階なので、各段階の向きが (1,1) に近づくことを数で確かめる）。
- 表示範囲の選び方（どの m でどの目盛りにするか）は教科書に決まりがないので検査しない。目盛りの数と描いた目盛りの位置が合うこと、
  矢印が範囲内に収まること、範囲が最大 200 までであることだけ確かめる。
- m = 4, 5 の青の矢印（(−1)^m 側の成分）：表示範囲が ±90, ±200 に広がると長さ 1/√2 は画面で 2 px に満たず、図は矢印を描かない
  （その成分の位置は、点線の折れ線の端で確かめる）。画面で 3 px 以上になる m では、矢印があることと先の位置を確かめる。
- 「m=1」などの点のラベルは重なると省かれるので、出ているラベルの数が m より小さいことだけ確かめる（位置は見ない）。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([[1, 2], [2, 1]])  # 本文の例の行列
P = sp.Matrix([[1, -1], [1, 1]])  # 本文の例の P
X0 = sp.Matrix([1, 0])  # 図の x（画面に書いてある例の点）
M = sp.Symbol("m", integer=True, positive=True)
TEXT_AM = sp.Rational(1, 2) * sp.Matrix([[3**M + (-1)**M, 3**M - (-1)**M], [3**M - (-1)**M, 3**M + (-1)**M]])  # 本文の A^m の式

RED, GRN, BLU = "#c0392b", "#1a7f37", "#1f4fb4"  # 要素を選ぶための色（赤 = A^m x、緑 = λ=3 側、青 = λ=−1 側）

MUTATIONS = [
    ("A^m x の第 2 成分の式を変える", "return [(p+q)/2,(p-q)/2];", "return [(p+q)/2,(p+q)/2];"),
    ("λ = −1 側の成分の符号を変える", "b=-Math.pow(-1,m)/2;", "b=Math.pow(-1,m)/2;"),
    ("3^m の表示を変える", 'document.getElementById("ol1").textContent=Math.pow(3,m);',
     'document.getElementById("ol1").textContent=Math.pow(3,m-1);'),
    ("(−1)^m の表示を変える", "String(Math.pow(-1,m))", "String(Math.pow(1,m))"),
    ("画面の行列の表示を変える", "<span>2&nbsp;&nbsp;1</span>", "<span>2&nbsp;&nbsp;3</span>"),
    ("λ = −1 の直線を y = x に描く", "y1:Y(-L),x2:X(-L),y2:Y(L),stroke:BLU", "y1:Y(L),x2:X(-L),y2:Y(-L),stroke:BLU"),
    ("これまでの像の点の位置をずらす", "var w=Amx(i), qx", "var w=Amx(i+1), qx"),
    ("初期点 x の位置を変える", "var x0=X(1), y0=Y(0);", "var x0=X(0), y0=Y(1);"),
    ("目盛りの数を変える", "txt(X(R),C+19,String(R)", "txt(X(R),C+19,String(2*R)"),
    ("直線のラベルの λ を変える", "y = −x（λ = −1）", "y = −x（λ = 1）"),
]


def amx(m: int) -> tuple[int, int]:
    v = A**m * X0
    return int(v[0]), int(v[1])


def tip(points: str) -> tuple[float, float]:
    """矢印の先（三角形の最初の頂点）。"""
    return tuple(float(t) for t in points.split()[0].split(","))


class S28(FigureCase):
    FID = "S28-1"

    def frame(self):
        """原点 O と、x = (1, 0) の点から、1 あたりの px（k）を求める。数学の座標 → viewBox の座標の変換を返す。"""
        o = self.attrs("#fig circle[r='2.5']", ["cx", "cy"])
        x = self.attrs("#fig circle[r='4']", ["cx", "cy"])
        self.assertEqual((len(o), len(x)), (1, 1), "原点 O と x の点が 1 つずつ")
        o, x = o[0], x[0]
        # x = (1, 0) は x 軸の正の側、原点と同じ高さ（座標はそのままの数なので 1e-6）
        self.assertLess(abs(x["cy"] - o["cy"]), 1e-6, "x の点が x 軸上に無い")
        k = x["cx"] - o["cx"]
        self.assertGreater(k, 0, "x の点が原点の右に無い")
        return o["cx"], o["cy"], k

    def to_math(self, px, py, fr):
        cx, cy, k = fr
        return (px - cx) / k, -(py - cy) / k

    def tips(self):
        """矢印の先（viewBox の座標）。赤・緑は必ず 1 つ。青（(−1)^m 側の成分、長さはいつも 1/√2）は、表示範囲が広がって
        点ほどの長さになると図が矢印を描かないので、0 か 1 つ（描くべきときに描いてあるかは、呼ぶ側で長さから確かめる）。"""
        out = {}
        for name, col in (("red", RED), ("grn", GRN), ("blu", BLU)):
            ps = self.attrs(f"#fig polygon[fill='{col}']", ["points"])
            if name == "blu":
                self.assertLessEqual(len(ps), 1, "blu の矢印の先が 2 つ以上")
            else:
                self.assertEqual(len(ps), 1, f"{name} の矢印の先が 1 つでない")
            if ps:
                out[name] = tip(ps[0]["points"])
        return out

    def test_textbook_values(self):
        # テストが使う A^m を、本文の P と対角化・本文の A^m の式で確かめる
        self.assertEqual(P.inv() * A * P, sp.diag(3, -1))
        for m in range(1, 6):
            self.assertEqual(A**m, TEXT_AM.subs(M, m))
            self.assertEqual(A**m, P * sp.diag(3**m, (-1)**m) * P.inv())

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("Am で点はどこへ向かうか", body)
        self.assertIn("3m 側の固有ベクトル方向", body)
        self.assertIn("本文の例：A = 1 2 2 1", body)
        self.assertIn("x = (1, 0)", body)
        labels = self.svg_text("#fig")
        self.assertIn("y = x（λ = 3）", labels)
        self.assertIn("y = -x（λ = -1）", labels)
        self.assertEqual(self.page.locator("#m").get_attribute("min"), "1")
        self.assertEqual(self.page.locator("#m").get_attribute("max"), "5")
        self.assertEqual(self.page.locator("#m").get_attribute("step"), "1")

    def test_readouts_for_each_m(self):
        for m in range(1, 6):
            self.set_range("#m", m)
            with self.subTest(m=m):
                # 表示は整数なので、ちょうど一致
                self.assertEqual(int(nums(self.text("#om"))[0]), m)
                self.assertEqual([int(v) for v in nums(self.text("#ov"))], list(amx(m)), "A^m x の表示")
                self.assertEqual(int(nums(self.text("#ol1"))[0]), 3**m, "3^m の表示")
                self.assertEqual(int(nums(self.text("#ol2"))[0]), (-1)**m, "(-1)^m の表示")

    def test_drawn_arrows_match_eigen_decomposition(self):
        for m in range(1, 6):
            self.set_range("#m", m)
            fr = self.frame()
            t = self.tips()
            red, grn = (self.to_math(*t[n], fr) for n in ("red", "grn"))
            v = amx(m)
            # x = 1/2 (1,1) − 1/2 (−1,1) なので、A^m x = 3^m/2 (1,1) − (−1)^m/2 (−1,1)
            c1, c2 = sp.Rational(1, 2), sp.Rational(-1, 2)
            self.assertEqual(c1 * sp.Matrix([1, 1]) + c2 * sp.Matrix([-1, 1]), X0)
            wg = 3**m * c1 * sp.Matrix([1, 1])
            wb = (-1)**m * c2 * sp.Matrix([-1, 1])
            with self.subTest(m=m):
                # 描いた座標はそのままの数（丸めなし）。k で割るので小さな数の誤差だけ：1e-6
                self.assertClose(red, v, 1e-6, "赤の矢印の先 = A^m x")
                self.assertClose(grn, [float(wg[0]), float(wg[1])], 1e-6, "緑の矢印 = 3^m × (1,1) 方向の成分")
                # 青の成分の長さは 1/√2 のまま。画面で 3 px 以上あるとき（矢印として見える長さ）は必ず描いてあること。
                # それより短いときは描かなくてもよいが、描くなら正しい先に（点線の折れ線の端では、どの m でも位置を確かめる）
                blue_px = float(wb.norm()) * fr[2]
                if blue_px >= 3:
                    self.assertIn("blu", t, f"青の矢印（(−1)^m 側の成分、画面で {blue_px:.1f} px）が無い")
                if "blu" in t:
                    self.assertClose(self.to_math(*t["blu"], fr), [float(wb[0]), float(wb[1])], 1e-6,
                                     "青の矢印 = (−1)^m × (−1,1) 方向の成分")
                # 平行四辺形の点線：緑の先 → A^m x → 青の先
                pl = self.attrs("#fig polyline", ["points"])
                self.assertEqual(len(pl), 1)
                pts = [self.to_math(*map(float, p.split(",")), fr) for p in pl[0]["points"].split()]
                self.assertEqual(len(pts), 3)
                for got, want in zip(pts, (wg, sp.Matrix(v), wb)):
                    self.assertClose(got, [float(want[0]), float(want[1])], 1e-6, "平行四辺形の点線")
                # 赤の軸の線（実線）が、原点から矢印の先の向きに伸びている
                shaft = [l for l in self.lines("#fig line") if l["stroke"] == RED and l["stroke-dasharray"] is None]
                self.assertEqual(len(shaft), 1, "A^m x の矢印の線が 1 本でない")
                s = shaft[0]
                self.assertClose(self.to_math(s["x1"], s["y1"], fr), [0, 0], 1e-6, "A^m x の矢印は原点から")
                cr = s["dx"] * v[1] - s["dy"] * v[0]
                self.assertLess(abs(cr) / (math.hypot(s["dx"], s["dy"]) * math.hypot(*v)), 1e-6, "矢印の線の向き")
                self.assertGreater(s["dx"] * v[0] + s["dy"] * v[1], 0)

    def test_direction_approaches_y_equals_x(self):
        angles = []
        for m in range(1, 6):
            self.set_range("#m", m)
            red = self.to_math(*self.tips()["red"], self.frame())
            # (1,1) との角度
            angles.append(abs(math.degrees(math.atan2(red[1], red[0])) - 45))
        want = [abs(math.degrees(math.atan2(amx(m)[1], amx(m)[0])) - 45) for m in range(1, 6)]
        self.assertClose(angles, want, 1e-4, "A^m x と (1,1) の角度")
        self.assertTrue(all(a > b for a, b in zip(angles, angles[1:])), f"m とともに (1,1) に近づかない: {angles}")

    def test_eigen_lines(self):
        for m in (1, 3, 5):
            self.set_range("#m", m)
            fr = self.frame()
            with self.subTest(m=m):
                for col, d in ((GRN, (1, 1)), (BLU, (1, -1))):
                    # 固有ベクトル方向の直線は点線・破線（同じ色の実線は、成分の矢印の軸）
                    ls = [l for l in self.lines("#fig line") if l["stroke"] == col and l["stroke-dasharray"] is not None]
                    self.assertEqual(len(ls), 1, f"{col} の直線が 1 本でない")
                    l = ls[0]
                    # 直線が原点を通り、向きが固有ベクトル（緑 = (1,1)、青 = (1,−1)）
                    p1, p2 = self.to_math(l["x1"], l["y1"], fr), self.to_math(l["x2"], l["y2"], fr)
                    mid = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
                    self.assertClose(mid, [0, 0], 1e-6, "直線の中点が原点")
                    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                    self.assertLess(abs(dx * d[1] - dy * d[0]) / math.hypot(dx, dy), 1e-6, "直線の向き")
                # A = (1 2; 2 1) で、(1,1) は λ=3、(1,−1) は λ=−1（ラベルの対応を行列で確かめる）
                self.assertEqual(A * sp.Matrix([1, 1]), 3 * sp.Matrix([1, 1]))
                self.assertEqual(A * sp.Matrix([1, -1]), -1 * sp.Matrix([1, -1]))

    def test_trail_of_earlier_images(self):
        for m in range(1, 6):
            self.set_range("#m", m)
            fr = self.frame()
            dots = self.attrs("#fig circle[fill='#e8a49c']", ["cx", "cy"])
            with self.subTest(m=m):
                got = sorted(self.to_math(d["cx"], d["cy"], fr) for d in dots)
                want = sorted(amx(i) for i in range(1, m))
                self.assertEqual(len(got), len(want), "これまでの像の点の数")
                for g, w in zip(got, want):
                    self.assertClose(g, w, 1e-6, "これまでの像の点")
                labels = [t for t in self.svg_text("#fig") if re.fullmatch(r"m=\d+", t)]
                for t in labels:
                    self.assertLess(int(t[2:]), m, f"まだ無い m のラベル: {t}")
                    self.assertGreaterEqual(int(t[2:]), 1)
                self.assertEqual(len(labels), len(set(labels)))

    def test_axis_scale_labels(self):
        for m in range(1, 6):
            self.set_range("#m", m)
            cx, cy, k = fr = self.frame()
            with self.subTest(m=m):
                ticks = [l for l in self.lines("#fig line") if l["stroke"] == "#666"]
                xt = [l for l in ticks if abs(l["x1"] - l["x2"]) < 1e-9]
                yt = [l for l in ticks if abs(l["y1"] - l["y2"]) < 1e-9]
                self.assertEqual((len(xt), len(yt)), (1, 1))
                rx = self.to_math(xt[0]["x1"], cy, fr)[0]
                ry = self.to_math(cx, yt[0]["y1"], fr)[1]
                # 目盛りの数（整数）と描いた目盛りの位置が合う。x と y で同じ縮尺
                nums_shown = [int(t) for t in self.svg_text("#fig") if re.fullmatch(r"\d+", t)]
                self.assertEqual(len(nums_shown), 2)
                self.assertClose([rx, ry], nums_shown, 1e-6, "目盛りの位置と数")
                rng = re.search(r"表示範囲 -(\d+)〜(\d+)", " ".join(self.svg_text("#fig")))
                self.assertIsNotNone(rng)
                self.assertEqual(int(rng.group(1)), nums_shown[0])
                self.assertEqual(int(rng.group(2)), nums_shown[0])
                # A^m x が表示範囲に収まり、範囲は最大 200
                self.assertGreaterEqual(nums_shown[0], max(abs(c) for c in amx(m)))
                self.assertLessEqual(nums_shown[0], 200)
                tx, ty = self.tips()["red"]
                self.assertTrue(0 <= tx <= 360 and 0 <= ty <= 360, "矢印の先が図の外")


if __name__ == "__main__":
    unittest.main()
