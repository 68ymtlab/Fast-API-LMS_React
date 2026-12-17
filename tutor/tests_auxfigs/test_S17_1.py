"""S17-1「行を足しても値が変わらない」：定理3.6(1)。A = (1 2; 3 4)（3.1 節の行列式の例、|A| = −2）の 1 行に 2 行の k 倍を加えて
(1+3k, 2+4k) にしても、行列式・平行四辺形の面積・底辺・高さが変わらないこと。切り替えで別の例 (1 2; −1 1)（|A| = 3）。
期待する値は、この 2 つの行列から Python（sympy・fractions）で計算する。

描いたものは、方眼（1 目盛り = 1）と軸の交点（原点）から、数学の座標に直して比べる：
青の矢印の先 = (c, d)、赤の矢印の先 = (a+kc, b+kd)、平行四辺形の 4 頂点、青を含む直線・赤の先が動く直線（平行で、間の幅 = 高さ）、
高さの線（青に垂直で、長さ = |A| / |(c, d)|）。

検査していないこと：
- 「高さ（一定）」「底辺」のラベルが、どの線の近くにあるか（置き場所は線を避けて自動で決まる。位置は検査しない決まり）。
- 帯の薄い塗り・直角の印・止め線（見た目の補助で、数の情報を持たない）。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction as F

import sympy as sp
from sympy.parsing.sympy_parser import implicit_multiplication_application, parse_expr, standard_transformations

from harness import FigureCase, norm, num

# 例：(a, b, c, d)。1 行 = (a, b)、2 行 = (c, d)
TEXTBOOK = (1, 2, 3, 4)  # 3.1 節の行列式の例 |1 2; 3 4| = −2
OTHER = (1, 2, -1, 1)  # 図の「高さが見やすい別の例」（教科書の例ではないと図に書いてある）
KS = (-2, -1.7, -1, -0.3, 0, 0.4, 1, 1.5, 2)  # スライダーの両端・途中・0

K = sp.Symbol("k")

MUTATIONS = [
    ("教科書の例の 2 行を変える", "{a:1,b:2,c:3,d:4,", "{a:1,b:2,c:3,d:5,"),
    ("1 行の第 2 成分を b+kc にする", "var rx=a+k*c, ry=b+k*d;", "var rx=a+k*c, ry=b+k*c;"),
    ("行列式の式の符号を変える", "var det=rx*d-ry*c;", "var det=rx*d+ry*c;"),
    ("面積に絶対値をつけない", "var area=Math.abs(det);", "var area=det;"),
    ("赤の矢印の先を誤った点に描く", "Rx=X(rx), Ry=Y(ry);", "Rx=X(rx), Ry=Y(rx);"),
    ("赤の先が動く直線を、赤の先からずらす", "var r0x=X(a), r0y=Y(b);", "var r0x=X(a), r0y=Y(b+1);"),
    ("高さの線の長さを変える", "var Fx=Tx-nx*hs, Fy=Ty-ny*hs", "var Fx=Tx-nx*hs*0.8, Fy=Ty-ny*hs*0.8"),
    ("平行四辺形の 3 つめの頂点を変える", "[X(rx+c),Y(ry+d)]", "[X(rx+c),Y(ry+c)]"),
    ("1 行の式の符号の表示を逆にする", 'return p+(q<0?MINUS:"+")+m+"k";', 'return p+(q<0?"+":MINUS)+m+"k";'),
    ("画面の 2 行の表示を変える", '["f21","m21"].forEach(function(id){ document.getElementById(id).textContent=fmt(c); });',
     '["f21","m21"].forEach(function(id){ document.getElementById(id).textContent=fmt(d); });'),
]

PX = 0.5  # 描いた座標は小数のまま属性に入る。比べる誤差は 0.5（viewBox の単位、ほぼ 1 画素の半分）まで


def det2(e):
    a, b, c, d = e
    return sp.Matrix([[a, b], [c, d]]).det()


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def parse_lin(s: str):
    """画面の「1+3k」「1−k」などを k の式に。"""
    tr = standard_transformations + (implicit_multiplication_application,)
    return sp.expand(parse_expr(norm(s).replace(" ", ""), local_dict={"k": K}, transformations=tr))


class S17(FigureCase):
    FID = "S17-1"

    # ---- 読む ----
    def frame(self):
        """方眼から 1 目盛りの長さ U、軸の交点から原点 (Ox, Oy) を読む（viewBox の単位）。"""
        d = self.page.locator('#dyn path[stroke="#e3e3e3"]').first.get_attribute("d")
        # 横の線は下から上へ（y が大きい方から）描いてあるので、並べ直してから間隔を取る
        xs = sorted(float(m) for m in re.findall(r"M(-?[\d.]+),-?[\d.]+V", d))
        ys = sorted(float(m) for m in re.findall(r"M-?[\d.]+,(-?[\d.]+)H", d))
        gaps = [q - p for p, q in zip(xs, xs[1:])] + [q - p for p, q in zip(ys, ys[1:])]
        U = sum(gaps) / len(gaps)
        self.assertLess(max(gaps) - min(gaps), 0.01, "方眼の間隔がそろっていない")
        axes = self.lines('#dyn line[stroke="#777"]')
        hor = [l for l in axes if abs(l["y1"] - l["y2"]) < 1e-6]
        ver = [l for l in axes if abs(l["x1"] - l["x2"]) < 1e-6]
        self.assertEqual((len(hor), len(ver)), (1, 1), "軸が 2 本でない")
        Ox, Oy = ver[0]["x1"], hor[0]["y1"]
        # 軸は方眼の線の上（原点は格子点）
        self.assertLess(min(abs(x - Ox) for x in xs), 0.01, "y 軸が方眼の線の上にない")
        self.assertLess(min(abs(y - Oy) for y in ys), 0.01, "x 軸が方眼の線の上にない")
        return U, Ox, Oy

    def to_math(self, fr, x, y):
        U, Ox, Oy = fr
        return ((x - Ox) / U, (Oy - y) / U)

    def screen(self):
        ids = ["f11", "f12", "f21", "f22", "m11", "m12", "m21", "m22", "detval", "detval2", "areaval", "kval", "exlab", "swap"]
        return {i: self.text("#" + i) for i in ids}

    # ---- 1 つの状態をまとめて確かめる ----
    def check_state(self, e, k):
        a, b, c, d = e
        kq = F(k).limit_denominator(10)
        row1 = (a + kq * c, b + kq * d)
        det = det2(e)
        with self.subTest(e=e, k=k):
            s = self.screen()
            # 画面の数は小数 1 桁に丸めてある：真の値はどれも 0.1 の倍数なので、丸めの幅の半分 0.05 で比べる
            tol = 0.05
            self.assertClose(num(s["kval"].split("=")[1]), k, tol, "k の表示")
            # 左の行列：1 行は a+kc, b+kd の式、2 行は c, d
            self.assertEqual(parse_lin(s["f11"]), a + c * K, f"1 行 1 列の式 {s['f11']!r}")
            self.assertEqual(parse_lin(s["f12"]), b + d * K, f"1 行 2 列の式 {s['f12']!r}")
            self.assertClose([num(s["f21"]), num(s["f22"])], [c, d], tol, "左の行列の 2 行")
            # 中の行列：k を入れた 1 行と、2 行
            self.assertClose([num(s["m11"]), num(s["m12"])], [float(row1[0]), float(row1[1])], tol, "k を入れた 1 行")
            self.assertClose([num(s["m21"]), num(s["m22"])], [c, d], tol, "中の行列の 2 行")
            # 行列式は k によらず ad−bc（k を入れた行列から計算しても同じ）
            self.assertEqual(sp.Matrix([[row1[0], row1[1]], [c, d]]).det(), det)
            self.assertClose(num(s["detval"]), float(det), tol, "行列式")
            self.assertClose(num(s["detval2"]), float(det), tol, "面積の行の行列式")
            self.assertClose(num(s["areaval"]), abs(float(det)), tol, "平行四辺形の面積")
            self.assertNotIn("-", s["areaval"], "面積に負の符号")

            # ---- 描いたもの ----
            fr = self.frame()
            U = fr[0]
            tolu = PX / U  # 0.5（viewBox の単位）を数学の座標に直した許容誤差
            blue = self.lines('#dyn line[stroke="#1565c0"][marker-end]')
            red = self.lines('#dyn line[stroke="#c62828"][marker-end]')
            self.assertEqual((len(blue), len(red)), (1, 1), "矢印が 1 本ずつでない")
            blue, red = blue[0], red[0]
            # 2 本の矢印は原点から
            self.assertClose(self.to_math(fr, blue["x1"], blue["y1"]), [0, 0], tolu, "青の矢印の始点")
            self.assertClose(self.to_math(fr, red["x1"], red["y1"]), [0, 0], tolu, "赤の矢印の始点")
            # 青の先 = 2 行 (c, d)（k で動かない）、赤の先 = 1 行 (a+kc, b+kd)
            self.assertClose(self.to_math(fr, blue["x2"], blue["y2"]), [c, d], tolu, "青の矢印の先")
            self.assertClose(self.to_math(fr, red["x2"], red["y2"]), [float(row1[0]), float(row1[1])], tolu, "赤の矢印の先")

            # 平行四辺形：O, 赤の先, 赤の先+青, 青の先
            pd = self.page.locator('#dyn path[fill="#666"]').first.get_attribute("d")
            pts = [tuple(map(float, p)) for p in re.findall(r"(-?[\d.]+(?:e-?\d+)?),(-?[\d.]+(?:e-?\d+)?)", pd)]
            self.assertEqual(len(pts), 4, "平行四辺形の頂点が 4 つでない")
            want = [(0, 0), row1, (row1[0] + c, row1[1] + d), (c, d)]
            for i, (p, w) in enumerate(zip(pts, want)):
                self.assertClose(self.to_math(fr, *p), [float(w[0]), float(w[1])], tolu, f"平行四辺形の頂点 {i}")
            mp = [self.to_math(fr, *p) for p in pts]
            shoelace = abs(sum(cross(mp[i], mp[(i + 1) % 4]) for i in range(4))) / 2
            # 頂点の誤差 tolu ずつ → 面積では周の長さ×tolu 程度
            self.assertClose(shoelace, abs(float(det)), 4 * (abs(c) + abs(d) + abs(float(row1[0])) + abs(float(row1[1]))) * tolu,
                             "描いた平行四辺形の面積")

            # 青を含む直線（原点を通り青と平行）、赤の先が動く直線（赤の先を通り青と平行）
            bl = self.lines('#dyn line[stroke="#1565c0"][stroke-dasharray]')
            rl = self.lines('#dyn line[stroke="#c62828"][stroke-dasharray]')
            self.assertEqual((len(bl), len(rl)), (1, 1), "点線・破線が 1 本ずつでない")
            v = (c, d)
            vn = math.hypot(*v)
            for name, ln, through in (("青を含む直線", bl[0], (0, 0)), ("赤の先が動く直線", rl[0], (float(row1[0]), float(row1[1])))):
                p1, p2 = self.to_math(fr, ln["x1"], ln["y1"]), self.to_math(fr, ln["x2"], ln["y2"])
                dirv = (p2[0] - p1[0], p2[1] - p1[1])
                self.assertLess(abs(cross(dirv, v)) / (math.hypot(*dirv) * vn), 0.002, f"{name}が青と平行でない")
                dist = abs(cross((through[0] - p1[0], through[1] - p1[1]), dirv)) / math.hypot(*dirv)
                self.assertLess(dist, tolu, f"{name}が通るべき点を通らない")
            # 2 本の直線の間の幅 = 高さ = |A| / |(c, d)|
            h = abs(float(det)) / vn
            q = self.to_math(fr, rl[0]["x1"], rl[0]["y1"])
            self.assertClose(abs(cross(q, v)) / vn, h, tolu, "2 本の直線の間の幅")

            # 高さの線：青に垂直、長さ = 高さ、一方の端は青を含む直線上、もう一方は赤の先が動く直線上
            hl = self.lines('#dyn line[stroke="#111"][stroke-width="3.2"]')
            self.assertEqual(len(hl), 1, "高さの線が 1 本でない")
            t, f = self.to_math(fr, hl[0]["x1"], hl[0]["y1"]), self.to_math(fr, hl[0]["x2"], hl[0]["y2"])
            hv = (t[0] - f[0], t[1] - f[1])
            self.assertClose(math.hypot(*hv), h, 2 * tolu, "高さの線の長さ")
            self.assertLess(abs(hv[0] * v[0] + hv[1] * v[1]) / (math.hypot(*hv) * vn), 0.01, "高さの線が青と垂直でない")
            self.assertLess(abs(cross(f, v)) / vn, tolu, "高さの線の足が青を含む直線上にない")
            r1 = (float(row1[0]), float(row1[1]))
            self.assertLess(abs(cross((t[0] - r1[0], t[1] - r1[1]), v)) / vn, tolu, "高さの線の上の端が赤の先の直線上にない")

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う行列式そのものを確かめる（3.1 節の例 −2、別の例 3）。1 行に 2 行の k 倍を足しても同じ
        self.assertEqual(det2(TEXTBOOK), -2)
        self.assertEqual(det2(OTHER), 3)
        a, b, c, d = sp.symbols("a b c d")
        self.assertEqual(sp.expand(sp.Matrix([[a + K * c, b + K * d], [c, d]]).det()), sp.expand(a * d - b * c))

    def test_initial_screen(self):
        body = self.body_text()
        self.assertIn("行を足しても値が変わらない", body)
        self.assertIn("表示中：教科書の例", body)
        s = self.screen()
        self.assertEqual(s["exlab"], "表示中：教科書の例")
        self.assertEqual(s["swap"], "見やすい例にする")
        self.assertEqual(norm(s["f11"]).replace(" ", ""), "1+3k")
        self.assertEqual(norm(s["f12"]).replace(" ", ""), "2+4k")
        self.assertRegex(body, r"平行四辺形の面積 2（行列式 -2 の絶対値）")
        labels = self.svg_text("#fig")
        self.assertIn("O", labels)
        self.assertTrue(any(x.startswith("高さ") for x in labels), labels)
        self.assertIn("底辺", labels)
        self.check_state(TEXTBOOK, 0)

    def test_slider_textbook_example(self):
        for k in KS:
            self.set_range("#k", k)
            self.check_state(TEXTBOOK, k)

    def test_other_example_and_back(self):
        self.set_range("#k", 1.3)
        self.click("#swap")
        s = self.screen()
        self.assertIn("教科書の例ではない", s["exlab"])
        self.assertEqual(s["swap"], "教科書の例にもどす")
        self.check_state(OTHER, 1.3)  # 切り替えても k はそのまま
        for k in KS:
            self.set_range("#k", k)
            self.check_state(OTHER, k)
        self.set_range("#k", -0.6)
        self.click("#swap")
        s = self.screen()
        self.assertEqual(s["exlab"], "表示中：教科書の例")
        self.assertEqual(s["swap"], "見やすい例にする")
        self.check_state(TEXTBOOK, -0.6)


if __name__ == "__main__":
    unittest.main()
