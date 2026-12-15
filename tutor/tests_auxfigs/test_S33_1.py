"""S33-1「法線ベクトルが平面を決める」：教科書の例題 1.10（点 A(1, 3, 2)、法線 n = (2, 4, 1)）の平面と、平面上を動く点 P。
期待する値は、A と n から Python で計算する（平面の式 2x + 4y + z = 16 も、テストの中で A と n から求める）。

図は 3 次元を平行投影で描いている。テストは、描いた座標軸（O から各軸の端 8 まで。計画の「各軸 0〜8」）から
「空間の点 → 画面の点」の対応を読み取り、点 A・点 P・法線の矢印・平面の板・直角の記号が、その対応どおりの場所に
描いてあることを確かめる（画面の縮尺・視点の向きの値そのものは使わない）。

検査していないこと：
- 「平面上のどの点でも」のうち、P が取れない点（図は x, y を刻みで動かす）。P をいろいろな場所へ動かして確かめる範囲に限る。
- 画面の上での角度が直角に見えるかどうか（平行投影では、空間の直角は画面の直角にならない。代わりに、投影がゆがんで
  いないこと・矢印の先が A + n の位置にあること・直角の記号が空間で正方形であることを確かめる）。
- 文字の位置・色・板の透明度。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction as F
from itertools import combinations

import sympy as sp

from harness import FigureCase, norm, nums

A = (1, 3, 2)  # 教科書の例題の点
N = (2, 4, 1)  # 教科書の例題の法線ベクトル
D = sum(a * n for a, n in zip(A, N))  # 平面 n·(X − A) = 0 の右辺：n·A（下の test_textbook_values で 16 を確かめる）
LIM = 8  # 計画：各軸 0〜8

MUTATIONS = [
    ("法線ベクトルの成分を変える", "N=[2,4,1]", "N=[2,4,2]"),
    ("点 A を平面の外へ動かす", "A=[1,3,2]", "A=[1,3,1]"),
    ("平面の式の右辺を変える", "D=16;", "D=18;"),
    ("P を動かす先の式を変える（平面から外れる）", "var z=D-2*x-4*y;", "var z=D-2*x-3*y;"),
    ("最初の P を平面の外に置く", "var P=[1,2,6];", "var P=[1,2,5];"),
    ("内積の計算を変える", "var d=dot(sub(P,A),N);", "var d=dot(sub(P,A),A);"),
    ("代入の式の係数の表示を変える", '" + 4·"', '" + 3·"'),
    ("画面の平面の式を変える", "2x + 4y + z = 16</span>", "2x + 4y + z = 18</span>"),
    ("画面の法線の成分を変える", "= (2, 4, 1)</span>", "= (2, 4, 2)</span>"),
    ("画面の点 A の座標を変える", "A(1, 3, 2)<br>", "A(1, 2, 2)<br>"),
    ("法線の矢印を A + n でない所へ描く", 'arrow(g,A,add(A,N),"#157a3a",5,16)', 'arrow(g,A,add(P,N),"#157a3a",5,16)'),
    ("投影をゆがめる（法線が板に垂直に見えなくなる）", "Uv=[-ca*se,-sa*se,ce];", "Uv=[-ca*se,-sa*se,1];"),
    ("直角の記号を正方形でなくする", "q2=add(A,mul(nh,s));", "q2=add(A,mul(nh,s*2));"),
    ("奥向きの法線の点線を逆にする", "var nBack=dot(N,Fv)<0;", "var nBack=dot(N,Fv)>0;"),
]

GREEN, BLACK, RED, GRAY = "#157a3a", "#111", "#c62222", "#999"
PX = 0.1  # 座標は丸めずに書いてあるので、画面の位置は 0.1（viewBox の単位）まで合うはず


def dot(u, v):
    return sum(a * b for a, b in zip(u, v))


def plane_cube_vertices():
    """平面 n·X = D と立方体 [0, LIM]^3 の辺の交点（板の角）。分数で計算する。"""
    corners = [(i * LIM, j * LIM, k * LIM) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    out = set()
    for p, q in combinations(corners, 2):
        if sum(a != b for a, b in zip(p, q)) != 1:
            continue
        fp, fq = dot(N, p) - D, dot(N, q) - D
        if fp == 0:
            out.add(tuple(F(c) for c in p))
        if fq == 0:
            out.add(tuple(F(c) for c in q))
        if fp * fq < 0:
            t = F(fp, fp - fq)
            out.add(tuple(F(a) + (F(b) - F(a)) * t for a, b in zip(p, q)))
    return sorted(out)


def poly_points(s: str) -> list[tuple[float, float]]:
    return [tuple(float(v) for v in pt.split(",")) for pt in s.split()]


class S33(FigureCase):
    FID = "S33-1"

    # ---- 読む ----
    def shown(self):
        """画面の P の座標・代入の式の数・内積の値。"""
        return nums(self.text("#pc")), nums(self.text("#sub")), self.text("#dot")

    def scene(self) -> dict:
        """描いたもの（viewBox の単位）。座標軸から「空間 → 画面」の対応 proj を作る。"""
        axes = [l for l in self.lines("#sv line") if l["stroke"] == GRAY]
        self.assertEqual(len(axes), 3, "座標軸が 3 本でない")
        o = (axes[0]["x1"], axes[0]["y1"])
        for l in axes:
            self.assertClose((l["x1"], l["y1"]), o, 1e-6, "座標軸の始点が 1 点でない")
        tips = [(l["x2"], l["y2"]) for l in axes]
        # 軸の名前：x, y, z の文字に、それぞれ一番近い軸の端
        pos = self.attrs("#sv text", ["x", "y"])
        txt = self.svg_text("#sv")
        col = {}
        for name in "xyz":
            p = [(d["x"], d["y"]) for d, t in zip(pos, txt) if t == name]
            self.assertEqual(len(p), 1, f"軸の名前 {name} が 1 つでない")
            col[name] = min(range(3), key=lambda i: math.dist(tips[i], p[0]))
        self.assertEqual(sorted(col.values()), [0, 1, 2], "軸の名前と軸が 1 対 1 でない")
        cols = [((tips[col[n]][0] - o[0]) / LIM, (tips[col[n]][1] - o[1]) / LIM) for n in "xyz"]  # 空間の 1 が画面でどれだけか

        def proj(p):
            return (o[0] + sum(float(c) * e[0] for c, e in zip(p, cols)), o[1] + sum(float(c) * e[1] for c, e in zip(p, cols)))

        circles = self.attrs("#sv circle", ["cx", "cy", "fill"])
        polys = [dict(d, pts=poly_points(d["points"])) for d in
                 self.attrs("#sv polygon", ["points", "fill", "stroke", "stroke-dasharray"])]
        return {
            "proj": proj, "cols": cols, "lines": self.lines("#sv line"), "polys": polys,
            "a": [(c["cx"], c["cy"]) for c in circles if c["fill"] == BLACK],
            "p": [(c["cx"], c["cy"]) for c in circles if c["fill"] == RED],
        }

    # ---- 動かす ----
    def drag_p_to(self, target) -> None:
        """赤い点 P をつかんで、空間の点 target が描かれる場所まで動かす。"""
        sc = self.scene()
        self.drag(self.svg_to_page("#sv", *sc["p"][0]), self.svg_to_page("#sv", *sc["proj"](target)))

    def rotate_view(self, dx: float, dy: float) -> None:
        """P から離れた所をつかんで動かす（視点が回る）。"""
        p = self.scene()["p"][0]
        start = max([(20, 20), (280, 20), (20, 310), (280, 310)], key=lambda c: math.dist(c, p))
        self.assertGreater(math.dist(start, p), 60)
        sx, sy = self.svg_to_page("#sv", *start)
        self.drag((sx, sy), (sx + dx, sy + dy), steps=6)

    # ---- まとめて確かめる ----
    def check_values(self):
        """画面の数：P は平面の上（2x + 4y + z = 16）、代入の式は P の数そのまま、AP·n = 0。戻り値は P。"""
        p, sub, d = self.shown()
        self.assertEqual(len(p), 3, f"P の座標が読めない: {p}")
        # P は 0.5 刻みの点なので、小数 1 桁の表示は丸めなしの値。分数にして、ちょうどの式で確かめる
        pf = [F(str(v)) for v in p]
        self.assertEqual(dot(N, pf), D, f"P{tuple(p)} が平面 2x + 4y + z = 16 の上に無い")
        self.assertTrue(all(0 <= c <= LIM for c in pf), f"P{tuple(p)} が 0〜8 の範囲の外")
        # 代入の式：2·x + 4·y + z = 16（係数は n の成分、右辺は計算した値）
        self.assertEqual(self.text("#sub"), f"{N[0]}·{self.fmt(pf[0])} + {N[1]}·{self.fmt(pf[1])} + {self.fmt(pf[2])} = {D}")
        self.assertEqual(sub, [N[0], p[0], N[1], p[1], p[2], float(dot(N, pf))])
        # AP·n：P と A と n から計算した値（0）が、画面の値
        self.assertEqual(dot([c - a for c, a in zip(pf, A)], N), 0)
        self.assertEqual(d, "0", "AP·n の表示が 0 でない")
        return pf

    @staticmethod
    def fmt(v: F) -> str:
        return str(int(v)) if v.denominator == 1 else str(float(v))

    def check_drawing(self, pf) -> bool:
        """描いたもの：A・P・法線の矢印・板・AP の矢印・直角の記号。戻り値：法線の矢印が点線（奥向き）かどうか。"""
        sc = self.scene()
        proj, cols = sc["proj"], sc["cols"]
        # 投影がゆがんでいない：画面の横・縦の向きが、空間で同じ長さで直交している（平行投影を正面から見た形）
        r1, r2 = [c[0] for c in cols], [c[1] for c in cols]
        s2 = dot(r1, r1)
        self.assertGreater(s2, 1.0)
        self.assertLess(abs(dot(r2, r2) - s2) / s2, 1e-6, "投影の縦と横の縮尺が違う")
        self.assertLess(abs(dot(r1, r2)) / s2, 1e-6, "投影がななめにゆがんでいる")
        # 点 A（黒）と点 P（赤）
        self.assertEqual(len(sc["a"]), 1)
        self.assertEqual(len(sc["p"]), 1)
        a2, p2, n2 = proj(A), proj(pf), proj([a + n for a, n in zip(A, N)])
        self.assertClose(sc["a"][0], a2, PX, "点 A の位置")
        self.assertClose(sc["p"][0], p2, PX, "点 P の位置（画面の座標の数と、描いた場所）")
        # 板：平面 2x + 4y + z = 16 と、0〜8 の立方体の交わり（角の集まりとして比べる）
        plate = [q for q in sc["polys"] if q["fill"] == GREEN and len(q["pts"]) >= 4]
        self.assertEqual(len(plate), 1, "板が 1 枚でない")
        want = sorted(proj(v) for v in plane_cube_vertices())
        got = sorted(plate[0]["pts"])
        self.assertEqual(len(got), len(want), "板の角の数")
        for g, w in zip(got, want):
            self.assertClose(g, w, PX, "板の角")
        # 法線の矢印（緑）：A から出て、先が A + n の位置
        shaft = [l for l in sc["lines"] if l["stroke"] == GREEN]
        self.assertEqual(len(shaft), 1, "緑の矢印の線が 1 本でない")
        self.assertClose((shaft[0]["x1"], shaft[0]["y1"]), a2, PX, "法線の矢印の始点が A でない")
        head = [q for q in sc["polys"] if len(q["pts"]) == 3 and GREEN in (q["fill"], q["stroke"])]
        self.assertEqual(len(head), 1, "緑の矢印の先が 1 つでない")
        self.assertClose(head[0]["pts"][0], n2, PX, "法線の矢印の先が A + n = (3, 7, 3) の位置でない")
        dashed = shaft[0]["stroke-dasharray"] not in (None, "", "none")
        # 点線は「板の向こう側（見る人から遠ざかる向き）」のしるし。見る人の向き = 画面の右 × 画面の上（右手系）
        up = [-c for c in r2]
        view = (r1[1] * up[2] - r1[2] * up[1], r1[2] * up[0] - r1[0] * up[2], r1[0] * up[1] - r1[1] * up[0])
        cosv = dot(N, view) / (math.sqrt(dot(N, N)) * math.sqrt(dot(view, view)))
        if abs(cosv) > 0.05:
            self.assertEqual(dashed, cosv < 0, f"法線の矢印の実線・点線が、向き（手前・奥）と合わない（cos = {cosv:.2f}）")
        # AP の矢印（黒）と直角の記号
        ap3 = [float(c - a) for c, a in zip(pf, A)]
        black = [l for l in sc["lines"] if l["stroke"] == BLACK and math.dist((l["x1"], l["y1"]), a2) < PX]
        marks = [q for q in sc["polys"] if len(q["pts"]) == 4 and q["fill"] == BLACK]
        if all(c == 0 for c in ap3):
            self.assertEqual(black, [], "P = A なのに AP の矢印がある")
            self.assertEqual(marks, [], "P = A なのに直角の記号がある")
            return dashed
        self.assertEqual(len(black), 1, "A から出る黒の矢印（AP）が 1 本でない")
        v, w = (black[0]["x2"] - a2[0], black[0]["y2"] - a2[1]), (p2[0] - a2[0], p2[1] - a2[1])
        self.assertLess(abs(v[0] * w[1] - v[1] * w[0]), PX * math.hypot(*w), "AP の矢印が A と P を結ぶ直線の上に無い")
        self.assertGreater(v[0] * w[0] + v[1] * w[1], 0, "AP の矢印が P と逆を向いている")
        tips = [q for q in sc["polys"] if len(q["pts"]) == 3 and q["fill"] == BLACK and math.dist(q["pts"][0], p2) < PX]
        self.assertEqual(len(tips), 1, "AP の矢印の先が P に無い")
        if marks:  # 直角の記号（AP が短く見えるときは描かない）
            self.assertEqual(len(marks), 1)
            m = marks[0]["pts"]
            self.assertClose(m[0], a2, PX, "直角の記号の角が A に無い")
            e1, e2 = (m[1][0] - m[0][0], m[1][1] - m[0][1]), (m[3][0] - m[0][0], m[3][1] - m[0][1])
            self.assertClose((m[2][0] - m[1][0], m[2][1] - m[1][1]), e2, PX, "直角の記号が平行四辺形でない")
            nn = (n2[0] - a2[0], n2[1] - a2[1])
            # 1 辺は AP の向き、もう 1 辺は n の向き
            self.assertLess(abs(e1[0] * w[1] - e1[1] * w[0]), PX * math.hypot(*w), "直角の記号の辺が AP の向きでない")
            self.assertLess(abs(e2[0] * nn[1] - e2[1] * nn[0]), PX * math.hypot(*nn), "直角の記号の辺が n の向きでない")
            self.assertGreater(e1[0] * w[0] + e1[1] * w[1], 0)
            self.assertGreater(e2[0] * nn[0] + e2[1] * nn[1], 0)
            # 空間での 2 辺の長さが同じ（正方形）：画面での長さの比に、空間の |AP|・|n| を掛けて比べる（縮尺によらない）
            s1 = math.hypot(*e1) / math.hypot(*w) * math.sqrt(dot(ap3, ap3))
            s2n = math.hypot(*e2) / math.hypot(*nn) * math.sqrt(dot(N, N))
            self.assertLess(abs(s1 - s2n) / s2n, 1e-3, "直角の記号が、空間で正方形でない")
        return dashed

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う平面の式そのものを、A と n から確かめる：n·(X − A) = 0 ⇔ 2x + 4y + z = 16
        x, y, z = sp.symbols("x y z")
        lhs = sp.expand(sum(n * (v - a) for n, v, a in zip(N, (x, y, z), A)))
        self.assertEqual(lhs, 2 * x + 4 * y + z - 16)
        self.assertEqual(D, 16)
        # 板の角は 4 つで、どの 2 つを結ぶ向きも n と直交する（板は n に垂直）
        vs = plane_cube_vertices()
        self.assertEqual(len(vs), 4)
        for p, q in combinations(vs, 2):
            self.assertEqual(dot(N, [a - b for a, b in zip(p, q)]), 0)

    def test_static_text_matches_the_example(self):
        body = self.body_text()
        self.assertIn("法線ベクトルが平面を決める", body)
        self.assertRegex(body, r"見るポイント：.*AP は法線 𝕟 と直角")
        self.assertIn(f"平面 {N[0]}x + {N[1]}y + z = {D} ／ A({A[0]}, {A[1]}, {A[2]})", body)
        self.assertIn(f"𝕟 = ({N[0]}, {N[1]}, {N[2]})", body)
        self.assertRegex(body, r"AP · 𝕟 = 0\b")
        labels = self.svg_text("#sv")
        for name in ("x", "y", "z", "O", "𝕟", "P", "A", "AP"):
            self.assertEqual(labels.count(name), 1, f"図の中のラベル {name}")

    def test_initial_state(self):
        pf = self.check_values()
        self.assertFalse(all(c == a for c, a in zip(pf, A)), "最初の P が A と同じ")
        dashed = self.check_drawing(pf)
        self.assertFalse(dashed, "最初の視点で、法線の矢印が点線（奥向き）")
        marks = [q for q in self.scene()["polys"] if len(q["pts"]) == 4 and q["fill"] == BLACK]
        self.assertEqual(len(marks), 1, "最初の状態で直角の記号が無い")

    def test_p_stays_on_the_plane_wherever_it_is_dragged(self):
        # 板の角・辺・内側・A そのもの（刻みの点）。動かした先が、そのまま P になる
        targets = [(0, 4, 0), (8, 0, 0), (4, 0, 8), (0, 2, 8), (2, 2, 4), (3, 1, 6), (F(1, 2), F(7, 2), 1),
                   (5, 1, 2), (F(5, 2), F(3, 2), 5), (6, F(1, 2), 2), (1, 3, 2), (0, 3, 4), (2, 3, 0)]
        seen = set()
        for t in targets:
            self.assertEqual(dot(N, t), D)  # テストの行き先そのものが平面の上
            self.drag_p_to(t)
            with self.subTest(target=tuple(float(c) for c in t)):
                pf = self.check_values()
                self.assertEqual(tuple(pf), tuple(F(c) for c in t), "P が、動かした先の点になっていない")
                self.check_drawing(pf)
                seen.add(tuple(pf))
        self.assertEqual(len(seen), len(targets))

    def test_dragging_outside_the_plate_keeps_p_on_the_plane(self):
        # 板の外（平面の上だが 0〜8 の外、平面から外れた点）へ引いても、P は板の上の点のまま
        seen = set()
        for t in [(10, -1, 0), (-2, 5, 0), (2, 0, 12), (4, 4, 4), (0, 0, 0), (8, 8, 8), (3, 3, 8)]:
            self.drag_p_to(t)
            with self.subTest(target=t):
                pf = self.check_values()
                self.check_drawing(pf)
                seen.add(tuple(pf))
        self.assertGreaterEqual(len(seen), 4, "P がほとんど動いていない")

    def test_rotating_the_view_keeps_everything_consistent(self):
        p0 = self.shown()[0]
        before = self.scene()["cols"]
        styles = set()
        for i, (dx, dy) in enumerate([(70, 0), (70, 20), (80, -30), (80, 0), (80, 30), (80, 0), (-60, -80), (-90, 60)]):
            self.rotate_view(dx, dy)
            with self.subTest(step=i):
                self.assertEqual(self.shown()[0], p0, "視点を回したら P の座標が変わった")
                pf = self.check_values()
                styles.add(self.check_drawing(pf))
        self.assertNotEqual(self.scene()["cols"], before, "視点が回っていない")
        self.assertEqual(styles, {False, True}, "手前向き（実線）と奥向き（点線）の両方を見ていない")
        # 回したあとも P を動かせて、平面の上にある
        for t in [(2, 2, 4), (0, 4, 0), (4, 0, 8)]:
            self.drag_p_to(t)
            with self.subTest(target=t):
                pf = self.check_values()
                self.check_drawing(pf)


if __name__ == "__main__":
    unittest.main()
