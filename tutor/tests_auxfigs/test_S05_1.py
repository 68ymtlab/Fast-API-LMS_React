"""S05-1「ka を k で動かす」：教科書の例のベクトル a = (2, 3) を、スライダーの k でスカラー倍した ka。
期待する値は、a = (2, 3) と k から Python で計算する（ka = (2k, 3k)、‖ka‖ = |k|·√(2²+3²)）。

検査していないこと：
- k < 0 で矢印の色が変わること（色そのものは検査しない決まり。向きが逆であることは、描いた矢印の先の座標で確かめる）。
- 直線が「薄い点線」であること・ラベルの置き場所（見た目・レイアウトなので検査しない）。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

from harness import FigureCase, norm, nums

A = (2, 3)  # 教科書の例 a = (2, 3)
NORM2_A = A[0] ** 2 + A[1] ** 2  # ‖a‖² = 13

MUTATIONS = [
    ("a の第 2 成分を変える", "var A1=2, A2=3;", "var A1=2, A2=4;"),
    ("ka の第 2 成分の式を変える（k < 0 で符号が消える）", "var x=A1*k, y=A2*k;", "var x=A1*k, y=A2*Math.abs(k);"),
    ("‖ka‖ の表示の √ の中を変える", "+'√13';", "+'√12';"),
    ("負の数の表示からマイナスを落とす", "s.replace('-','−')", "s.replace('-','')"),
    ("「向きが逆」の注記を出す条件を変える", "if(k<0){ note.setAttribute", "if(k<-0.5){ note.setAttribute"),
    ("描く ka の矢印の先を変える", "arrow(gK,X(0),Y(0),X(x),Y(y),col,5,16,false);", "arrow(gK,X(0),Y(0),X(x),Y(-y),col,5,16,false);"),
    ("描く直線の端を変える", "ln.setAttribute('x2',X(A1*t[1]));", "ln.setAttribute('x2',X(A2*t[1]));"),
    ("k = 0 の点の位置を変える", "gK.appendChild(el('circle',{cx:X(0),cy:Y(0)", "gK.appendChild(el('circle',{cx:X(1),cy:Y(0)"),
    ("凡例の点の座標を変える", "O と (2, 3) を通る直線", "O と (3, 2) を通る直線"),
    ("k=1 のボタンで別の k にする", "slider.value=1; draw(1);", "slider.value=1; draw(2);"),
]


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


class S05(FigureCase):
    FID = "S05-1"

    # ---- 図の座標（縮尺によらない形に直す） ----
    def frame(self):
        """原点（軸の交点）と 1 目盛の長さ（目盛線の間隔）。viewBox の単位。"""
        axes = self.lines("#axes line")
        hor = [l for l in axes if l["y1"] == l["y2"]]
        ver = [l for l in axes if l["x1"] == l["x2"]]
        self.assertEqual((len(hor), len(ver)), (1, 1), "軸が 2 本でない")
        ox, oy = ver[0]["x1"], hor[0]["y1"]
        xs = sorted({l["x1"] for l in self.lines("#grid line") if l["x1"] == l["x2"]})
        gaps = [b - a for a, b in zip(xs, xs[1:])]
        self.assertTrue(gaps and max(gaps) - min(gaps) < 1e-6, "目盛線の間隔がそろっていない")
        return ox, oy, gaps[0]

    def tip(self, group):
        """矢印の頭（polygon の最初の点）を、目盛の単位・数学の向き（上が正）で。矢印が無ければ None。"""
        polys = self.attrs(f"{group} polygon", ["points"])
        if not polys:
            return None
        self.assertEqual(len(polys), 1, f"{group} の矢印が 1 本でない")
        px, py = (float(v) for v in str(polys[0]["points"]).split()[0].split(","))
        ox, oy, u = self.frame()
        return ((px - ox) / u, -(py - oy) / u)

    def state(self):
        """画面の k・ka の成分（k = 0 のときは None）・‖ka‖ の欄・注記。"""
        k = nums(self.text("#kv"))
        self.assertEqual(len(k), 1)
        cv = self.text("#cv")
        comps = None if cv == "0" else nums(cv)
        return k[0], comps, self.text("#nv"), norm(self.page.locator("#fig > text").first.text_content())

    def norm_value(self, s):
        """「2.0√13」「√13」「0」を (係数, √ の中) に。"""
        if s == "0":
            return 0.0, None
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)?√(\d+)", s)
        self.assertIsNotNone(m, f"‖ka‖ の表示が読めない: {s!r}")
        return (float(m.group(1)) if m.group(1) else 1.0), int(m.group(2))

    # ---- 検査 ----
    def test_textbook_values(self):
        self.assertEqual(NORM2_A, 13)
        # 性質 (5)：‖ka‖ = |k|‖a‖ を、刻み 0.1 の k で確かめておく（テストが使う式そのもの）
        for i in range(-20, 21):
            k = Fraction(i, 10)
            self.assertEqual((k * A[0]) ** 2 + (k * A[1]) ** 2, k * k * NORM2_A)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("ka を k で動かす", body)
        self.assertIn("見るポイント：k が負になった瞬間に向きが反転し、長さは |k| 倍", body)
        self.assertIn("‖ka‖ = |k|·‖a‖ =", body)
        legend = self.text(".legend")
        self.assertEqual(nums(legend), [float(A[0]), float(A[1])], "凡例の点が a でない")
        labels = self.svg_text("#fig")
        for lab in ("x", "y", "O", "a", "ka"):
            self.assertIn(lab, labels)
        # スライダーは -2 から 2、0 を通る
        s = self.attrs("#k", ["min", "max", "step"])[0]
        self.assertEqual((s["min"], s["max"]), (-2.0, 2.0))
        self.assertAlmostEqual((0 - s["min"]) / s["step"] % 1, 0.0, places=9)

    def test_fixed_arrow_a_and_dashed_line(self):
        # 細い黒の矢印 a の先が (2, 3)（目盛の単位。座標は丸めていないので 1e-6）
        self.assertClose(self.tip("#aArrow"), A, 1e-6, "a の矢印の先")
        # 点線の両端が、O と (2, 3) を通る直線の上にある（px のまま外積で）
        ox, oy, u = self.frame()
        ln = self.lines("#ln")[0]
        for x, y in ((ln["x1"], ln["y1"]), (ln["x2"], ln["y2"])):
            p = ((x - ox) / u, -(y - oy) / u)
            self.assertLess(abs(cross(p, A)) / math.hypot(*A), 1e-6, f"点線の端 {p} が直線の上に無い")
        # 点線は原点の両側へのびる（k < 0 の先も乗るように）
        ends = [((ln["x1"] - ox) * A[0] - (ln["y1"] - oy) * A[1]), ((ln["x2"] - ox) * A[0] - (ln["y2"] - oy) * A[1])]
        self.assertLess(ends[0] * ends[1], 0, "点線が原点の片側にしかない")

    def test_ka_at_many_k(self):
        for k in (-2, -1.7, -1, -0.5, -0.3, -0.1, 0.1, 0.4, 1, 1.3, 2):
            self.set_range("#k", k)
            kk, comps, nv, note = self.state()
            with self.subTest(k=k):
                kf = Fraction(k).limit_denominator(10)
                # 画面の k はスライダーの値（小数 1 桁）
                self.assertClose(kk, float(kf), 1e-9, "k の表示")
                # 成分 (2k, 3k)：表示は小数 1 桁で、2k・3k は小数 1 桁でちょうど表せるので丸めの誤差だけ（1e-9）
                self.assertIsNotNone(comps, "k ≠ 0 なのに ka = 0 と出た")
                self.assertClose(comps, [float(kf * A[0]), float(kf * A[1])], 1e-9, "ka の成分")
                # ‖ka‖ = |k|·√13：√ の中は 13、係数は |k|（小数 1 桁でちょうど表せる）
                coef, rad = self.norm_value(nv)
                self.assertEqual(rad, NORM2_A, "‖a‖² が 13 でない")
                self.assertClose(coef, float(abs(kf)), 1e-9, "‖ka‖ の係数")
                # 描いた ka の矢印の先が k × (2, 3)（目盛の単位。座標は丸めていないので 1e-6）
                t = self.tip("#kArrow")
                self.assertIsNotNone(t, "k ≠ 0 なのに矢印が無い")
                self.assertClose(t, [float(kf) * A[0], float(kf) * A[1]], 1e-6, "描いた ka の先")
                # 向き：k < 0 なら a と逆（内積が負）、k > 0 なら同じ
                self.assertEqual(t[0] * A[0] + t[1] * A[1] > 0, k > 0)
                # 「向きが逆」の注記は k < 0 のときだけ
                if k < 0:
                    self.assertIn("k < 0：向きが逆", note)
                else:
                    self.assertEqual(note, "")
                self.assertEqual(self.page.locator("#kArrow circle").count(), 0)
                self.assertIn("ka", self.svg_text("#labs"))

    def test_k_zero_is_the_zero_vector(self):
        self.set_range("#k", 0)
        kk, comps, nv, note = self.state()
        self.assertEqual(kk, 0.0)
        self.assertIsNone(comps, "k = 0 で ka が 0 と出ない")
        self.assertEqual(nv, "0")
        self.assertIn("ゼロ・ベクトル", note)
        self.assertNotIn("向きが逆", note)
        self.assertIsNone(self.tip("#kArrow"), "k = 0 なのに矢印がある")
        # 点は原点に 1 つ
        ox, oy, u = self.frame()
        cs = self.attrs("#kArrow circle", ["cx", "cy"])
        self.assertEqual(len(cs), 1)
        self.assertClose([(cs[0]["cx"] - ox) / u, -(cs[0]["cy"] - oy) / u], [0, 0], 1e-6, "k = 0 の点")
        self.assertIn("ka = 0", norm(" ".join(self.svg_text("#labs"))))
        # a は残っている
        self.assertClose(self.tip("#aArrow"), A, 1e-6, "a の矢印の先")

    def test_initial_state_and_reset_button(self):
        kk, comps, nv, note = self.state()
        self.assertEqual(kk, 1.0)
        self.assertClose(comps, A, 1e-9, "最初の ka")
        self.assertEqual(self.norm_value(nv), (1.0, NORM2_A))
        self.assertClose(self.tip("#kArrow"), A, 1e-6, "最初の ka の先")
        self.set_range("#k", -1.7)
        self.click("#reset")
        kk, comps, nv, note = self.state()
        self.assertEqual(kk, 1.0, "k=1 のボタンで k が 1 にならない")
        self.assertClose(comps, A, 1e-9, "ボタンのあとの ka")
        self.assertClose(self.tip("#kArrow"), A, 1e-6, "ボタンのあとの ka の先")
        self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
