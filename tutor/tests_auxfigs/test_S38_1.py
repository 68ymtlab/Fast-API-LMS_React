"""S38-1「基底を取り替えても同じ平面」：教科書の例題A.1 の W = {3x1 + 2x2 + x3 = 0} と、基底A = (1,0,-3),(0,1,-2)、
【注】の基底B = (-2,3,0),(-1,0,3)。ボタンで基底を切り替え、ドラッグで視点を回す。
期待する値は、これらの数から Python で計算する。

描いた図の確かめ方：図は 3 次元を画面へ線形に写している（正射影）。描いた座標軸の線（-4e_i から 4e_i）から、
画面への写し方 M（2×3）を読み取る。そのうえで
- 描いた矢印の先 = M × 教科書のベクトル
- 描いた板 = M × （平面 W と立方体 -4≦x_i≦4 の共通部分の多角形。Python で計算）
- 格子の線 = 今の基底 u, v について「k u を通り v に平行」か「l v を通り u に平行」（k, l は整数）
を確かめる。M は図から読むが、比べる相手（ベクトル・平面・多角形）はテスト側で計算したもの。

検査していないこと：
- 切り替えのアニメーションの途中で矢印が板の上にあること：1 つの視点の画面では、平面 W 上の点とそうでない点を
  区別できない（W は画面に 1 対 1 に写る）ため。終わった状態（基底A・基底B）だけを確かめる。
- 文字・ラベルの位置（矢印の名前が矢印の近くにあるか）：レイアウトに依存するため。ただし軸の名前 x1, x2, x3 は、
  どの軸の延長上にあるか（向き）だけ確かめる。
- 色・線の太さ・板の透明度：見た目そのものなので。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction
from itertools import product

import sympy as sp

from harness import FigureCase, norm, nums

N = sp.Matrix([3, 2, 1])  # W の条件式 3x1 + 2x2 + x3 = 0 の係数
BASES = {  # 教科書の例題A.1（基底A）と【注】（基底B）
    "A": [sp.Matrix([1, 0, -3]), sp.Matrix([0, 1, -2])],
    "B": [sp.Matrix([-2, 3, 0]), sp.Matrix([-1, 0, 3])],
}
NAME = {"A": "𝕒", "B": "𝕓"}
BOX = 4  # 座標空間の範囲 -4〜4（図の計画）

BLUE, ORANGE = "#1558b0", "#b35a00"  # 1 本目・2 本目の矢印（要素を選ぶのに使う）

MUTATIONS = [
    ("基底B の 2 本目の成分を変える", "var B=[[-2,3],[-1,0]];", "var B=[[-2,3],[-1,1]];"),
    ("平面の式（x3 の決め方）を変える", "return [p[0],p[1],-3*p[0]-2*p[1]];", "return [p[0],p[1],-3*p[0]+2*p[1]];"),
    ("画面の条件式の符号を変える", "W：3x₁ + 2x₂ + x₃ = 0", "W：3x₁ + 2x₂ − x₃ = 0"),
    ("次元の表示を変える", "dim W = 2<br>", "dim W = 3<br>"),
    ("成分の表示からマイナスを落とす", ".replace('-','−')", ".replace('-','')"),
    ("軸の名前 x1 と x2 を入れ替える", "[[[4,0,0],'1'],[[0,4,0],'2']", "[[[4,0,0],'2'],[[0,4,0],'1']"),
    ("2 本目の矢印を 1 本目の位置に描く", "arrow(q2,'#b35a00');", "arrow(q1,'#b35a00');"),
    ("格子の線の向きを変える", "var sg=clipLine([k*u[0],k*u[1]],v);", "var sg=clipLine([k*u[0],k*u[1]],u);"),
]


def cross2(a, b):
    return a[0] * b[1] - a[1] * b[0]


def board_vertices():
    """平面 W と立方体 -4≦x_i≦4 の共通部分（多角形）の頂点。立方体の辺と平面の交点（分数で正確に）。"""
    n = [int(c) for c in N]
    pts = set()
    corners = list(product((-BOX, BOX), repeat=3))
    for p in corners:
        for q in corners:
            if sum(a != b for a, b in zip(p, q)) != 1 or p > q:
                continue
            fp, fq = sum(a * b for a, b in zip(n, p)), sum(a * b for a, b in zip(n, q))
            if fp == 0:
                pts.add(p)
            if fq == 0:
                pts.add(q)
            if fp * fq < 0:
                t = Fraction(fp, fp - fq)
                pts.add(tuple(Fraction(a) + t * (b - a) for a, b in zip(p, q)))
    return [tuple(float(c) for c in v) for v in pts]


class S38(FigureCase):
    FID = "S38-1"

    # ---- 読む ----
    def camera(self):
        """描いた軸の線から、原点の画面座標 o と写し方 M の列 M e_i（画面の座標：右が x、下が y）。"""
        ax = [l for l in self.attrs("#fig > line", ["x1", "y1", "x2", "y2", "stroke", "stroke-dasharray"])
              if l["stroke-dasharray"] == "4 3"]
        self.assertEqual(len(ax), 3, "座標軸の線が 3 本でない")
        cols = [((l["x2"] - l["x1"]) / (2 * BOX), (l["y2"] - l["y1"]) / (2 * BOX)) for l in ax]
        circ = self.attrs("#fig > circle", ["cx", "cy"])[0]
        o = (circ["cx"], circ["cy"])
        for l in ax:  # 軸の中点が原点（-4e_i と 4e_i の真ん中）
            self.assertClose([(l["x1"] + l["x2"]) / 2, (l["y1"] + l["y2"]) / 2], o, 1e-6, "軸の中点が原点でない")
        return o, cols, ax

    @staticmethod
    def M(cols, v):
        return (sum(cols[i][0] * float(v[i]) for i in range(3)), sum(cols[i][1] * float(v[i]) for i in range(3)))

    def tips(self):
        """矢印の先（三角形の頂点の 1 つ目）。青 = 1 本目、橙 = 2 本目。"""
        out = {}
        for c in (BLUE, ORANGE):
            ps = [p for p in self.attrs("#fig > polygon", ["points", "fill"]) if p["fill"] == c]
            self.assertEqual(len(ps), 1, f"矢印 {c} が 1 本でない")
            xs = [float(s) for s in ps[0]["points"].split()]
            out[c] = (xs[0], xs[1])
        return out[BLUE], out[ORANGE]

    def board(self):
        d = self.attrs("#fig > path", ["d"])[0]["d"]
        xs = [float(s) for s in re.findall(r"-?\d+(?:\.\d+)?", d)]
        return list(zip(xs[0::2], xs[1::2]))

    def grid(self):
        return self.attrs("#fig g line", ["x1", "y1", "x2", "y2"])

    def names(self):
        s = self.text("#names")
        out = []
        for k in ("₁", "₂"):
            m = re.search(r"([𝕒𝕓])" + k + r" = \(([^)]*)\)", s)
            self.assertIsNotNone(m, f"成分の表示が読めない: {s!r}")
            out.append((m.group(1), nums(m.group(2))))
        return out

    def switch(self, which):
        self.click("#b" + which, wait_ms=1000)  # 切り替えは 0.7 秒の動き。終わるのを待つ

    # ---- 確かめる ----
    def check_drawing(self, which):
        o, cols, _ = self.camera()
        u3, v3 = BASES[which]
        U, V = self.M(cols, u3), self.M(cols, v3)
        t1, t2 = self.tips()
        # 矢印の先の座標は小数 1 桁で書いてある：誤差 0.05 ずつ → 0.1
        self.assertClose(t1, [o[0] + U[0], o[1] + U[1]], 0.1, f"基底{which} の 1 本目の矢印")
        self.assertClose(t2, [o[0] + V[0], o[1] + V[1]], 0.1, f"基底{which} の 2 本目の矢印")
        # 描いた 2 本が画面で同じ直線上にない（1 次独立）
        a, b = (t1[0] - o[0], t1[1] - o[1]), (t2[0] - o[0], t2[1] - o[1])
        self.assertGreater(abs(cross2(a, b)) / (math.hypot(*a) * math.hypot(*b)), 0.1, "描いた 2 本が平行")

        # 板 = M ×（平面 W と立方体の共通部分）。path は小数 1 桁：0.05 ずつ → 0.1、重なった点は 0.2 以内を 1 つと数える
        got = []
        for p in self.board():
            if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 0.2 for q in got):
                got.append(p)
        want = [(o[0] + self.M(cols, v)[0], o[1] + self.M(cols, v)[1]) for v in board_vertices()]
        self.assertEqual(len(got), len(want), f"板の頂点の数 画面 {got} / 計算 {want}")
        for w in want:
            self.assertLess(min(math.hypot(w[0] - g[0], w[1] - g[1]) for g in got), 0.1, f"板の頂点 {w} が描かれていない")

        # 格子：どの線も「k U を通り V に平行」か「l V を通り U に平行」で、k, l は整数
        det = cross2(U, V)
        fam = {"U": set(), "V": set()}
        for l in self.grid():
            d = (l["x2"] - l["x1"], l["y2"] - l["y1"])
            if math.hypot(*d) < 1e-6:
                continue
            p = (l["x1"] - o[0], l["y1"] - o[1])
            if abs(cross2(d, V)) / (math.hypot(*d) * math.hypot(*V)) < 1e-6:
                k = cross2(p, V) / det  # p = k U + t V の k
                fam["V"].add(round(k))
            elif abs(cross2(d, U)) / (math.hypot(*d) * math.hypot(*U)) < 1e-6:
                k = cross2(U, p) / det  # p = s U + k V の k
                fam["U"].add(round(k))
            else:
                self.fail(f"基底{which}：格子の線 {l} がどちらのベクトルにも平行でない")
            self.assertLess(abs(k - round(k)), 1e-6, f"基底{which}：格子の線が整数倍の点を通らない（{k}）")
        for f in ("U", "V"):  # 原点を通る線と、その両隣が両方の向きにある
            self.assertTrue({-1, 0, 1} <= fam[f], f"基底{which}：格子の線（{f} の向き）が足りない {sorted(fam[f])}")

    def check_text(self, which):
        body = self.body_text()
        m = re.search(r"W：(.*?)= 0", body)
        self.assertIsNotNone(m, "条件式が無い")
        eq = m.group(1).replace(" ", "")
        coef = []
        for s in ("₁", "₂", "₃"):
            mm = re.search(r"([+-]?)(\d*)x" + s, eq)
            self.assertIsNotNone(mm, f"条件式に x{s} が無い: {eq}")
            coef.append((-1 if mm.group(1) == "-" else 1) * int(mm.group(2) or 1))
        self.assertEqual(coef, [int(c) for c in N], "条件式の係数")
        self.assertEqual(eq.count("x"), 3, "条件式の項の数")
        # dim W = 3 - rank(条件式の係数の行列)
        self.assertRegex(body, r"dim W = %d(?!\d)" % (3 - N.T.rank()))
        got = self.names()
        for i, (nm, v) in enumerate(got):
            self.assertEqual(nm, NAME[which], "ベクトルの名前")
            self.assertEqual(v, [float(c) for c in BASES[which][i]], f"基底{which} の {i + 1} 本目の成分")
        # 矢印の名前（SVG）：𝕒1, 𝕒2 または 𝕓1, 𝕓2
        labels = [t.replace(" ", "") for t in self.svg_text("#fig")]
        for k in ("1", "2"):
            self.assertIn(NAME[which] + k, labels)
        self.assertNotIn(NAME["B" if which == "A" else "A"] + "1", labels)

    # ---- テスト ----
    def test_textbook_values(self):
        # 4 本とも W 上、どちらの基底も 1 次独立、4 本合わせても階数 2（同じ平面を張る）、dim W = 2
        for vs in BASES.values():
            for v in vs:
                self.assertEqual((N.T * v)[0], 0)
            self.assertEqual(sp.Matrix.hstack(*vs).rank(), 2)
        self.assertEqual(sp.Matrix.hstack(*BASES["A"], *BASES["B"]).rank(), 2)
        self.assertEqual(3 - N.T.rank(), 2)
        # 板の多角形の頂点はすべて W 上・立方体の中
        for v in board_vertices():
            self.assertAlmostEqual(sum(float(a) * b for a, b in zip(N, v)), 0, places=9)
            self.assertTrue(all(abs(c) <= BOX + 1e-9 for c in v))

    def test_initial_basis_A_text(self):
        self.check_text("A")

    def test_initial_basis_A_drawing(self):
        self.check_drawing("A")

    def test_axis_labels_on_their_axes(self):
        o, cols, ax = self.camera()
        texts = self.page.locator("#fig > text").evaluate_all(
            "els => els.map(e => [e.textContent, +e.getAttribute('x'), +e.getAttribute('y')])")
        for i in range(3):
            hit = [t for t in texts if norm(t[0]).replace(" ", "") == f"x{i + 1}"]
            self.assertEqual(len(hit), 1, f"軸の名前 x{i + 1}")
            # 名前は軸の正の端の延長上（y は文字の下げ 5 を見込み、向きの差 8° 以内）
            d = (hit[0][1] - o[0], hit[0][2] - 5 - o[1])
            c = cols[i]
            self.assertGreater((d[0] * c[0] + d[1] * c[1]) / (math.hypot(*d) * math.hypot(*c)), math.cos(math.radians(8)),
                               f"x{i + 1} の名前が x{i + 1} 軸の上にない")

    def test_switch_to_B_and_back(self):
        board_a = self.board()
        self.switch("B")
        self.check_text("B")
        self.check_drawing("B")
        # 板そのものは変わらない（同じ平面）
        self.assertEqual(self.board(), board_a, "基底を替えたら板が変わった")
        self.switch("A")
        self.check_text("A")
        self.check_drawing("A")

    def test_after_rotating_the_view(self):
        box = self.page.locator("#fig").bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.drag((cx, cy), (cx + 70, cy + 40))
        _, cols0, _ = self.camera()
        self.check_drawing("A")
        self.switch("B")
        self.check_drawing("B")
        self.drag((cx, cy), (cx - 120, cy - 60))
        _, cols1, _ = self.camera()
        self.assertGreater(max(abs(a - b) for c0, c1 in zip(cols0, cols1) for a, b in zip(c0, c1)), 0.5, "視点が回っていない")
        self.check_drawing("B")
        self.check_text("B")


if __name__ == "__main__":
    unittest.main()
