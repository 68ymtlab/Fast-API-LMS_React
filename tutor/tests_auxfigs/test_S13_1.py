"""S13-1「Rθ のあと R−θ で元に戻る」：点 P(2, 2) を θ 回した像 Q = R_θ P と、「戻す」で R_{−θ} を施すと P に戻ること。
期待する値は、P = (2, 2) と回転行列の定義（教科書：(R_θ)^{-1} = R_{−θ}）から Python で計算する。

検査していないこと：
- 「戻す」のアニメーションの途中の動き（なめらかさ・速さ）。途中で 1 回だけ、点が円の上で P と Q の間にあることは確かめる。
- 点・弧・矢じりの色や太さ、文字の位置（レイアウトに依存するため。要素を選ぶのに id を使う）。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

P = (2, 2)  # 本文の図の初期点（計画の P(2,2)）
th = sp.symbols("theta", real=True)


def R(t):
    """回転行列 R_t（教科書の定義：反時計回り）。"""
    return sp.Matrix([[sp.cos(t), -sp.sin(t)], [sp.sin(t), sp.cos(t)]])


MUTATIONS = [
    ("初期点を変える", "var P=[2,2];", "var P=[2,3];"),
    ("回転の向きを逆にする", "return [[c,-si],[si,c]];", "return [[c,si],[-si,c]];"),
    ("R−θ の (1,2) 成分の表示の符号を変える", "E('b12').textContent=f(si);", "E('b12').textContent=f(-si);"),
    ("Rθ の (2,1) 成分の表示の符号を変える", "E('a21').textContent=f(si);", "E('a21').textContent=f(-si);"),
    ("戻すときの行列を Rθ にする", "var Rinv=[[c,si],[-si,c]];", "var Rinv=[[c,-si],[si,c]];"),
    ("最後の式の表示を変える", "'<br>R<sub>−θ</sub>R<sub>θ</sub> = E'", "'<br>R<sub>θ</sub>R<sub>θ</sub> = E'"),
    ("P のラベルを変える", "tp.textContent='P(2, 2)';", "tp.textContent='P(2, 3)';"),
    ("行きの弧の向きを逆にする", "arcPath(base,base+theta)", "arcPath(base,base-theta)"),
    ("度とラジアンの換算を変える", "theta=deg*Math.PI/180;", "theta=deg*Math.PI/90;"),
]

# 画面の数は小数 2 桁：丸めの誤差 0.005 に、浮動小数の分を少し足す
TOL = 0.006


def path_points(d: str) -> list[tuple[float, float]]:
    """path の d（M x y L x y ...）を点の並びに。"""
    v = [float(s) for s in re.findall(r"-?\d+(?:\.\d+)?", d or "")]
    return list(zip(v[0::2], v[1::2]))


class S13(FigureCase):
    FID = "S13-1"

    # ---- 読む ----
    def origin(self):
        """座標軸の 2 本の交点（viewBox の単位）。"""
        ax = self.lines("svg > line:not([id])")
        h = [l for l in ax if abs(l["dy"]) < 1e-9][0]
        v = [l for l in ax if abs(l["dx"]) < 1e-9][0]
        return v["x1"], h["y1"]

    def unit(self):
        """方眼の間隔（1 目盛の px）。縦線の x 座標の間隔から。"""
        xs = sorted({l["x1"] for l in self.lines("#grid line") if abs(l["dx"]) < 1e-9})
        gaps = {round(b - a, 6) for a, b in zip(xs, xs[1:])}
        self.assertEqual(len(gaps), 1, f"方眼の間隔がそろっていない {gaps}")
        return gaps.pop()

    def drawn(self, sel):
        """円の中心を、原点からの向き（数学の向き：上が正、px）で。"""
        o = self.origin()
        c = self.attrs(sel, ["cx", "cy"])[0]
        return c["cx"] - o[0], -(c["cy"] - o[1])

    def to_math(self, pts):
        o = self.origin()
        return [(x - o[0], -(y - o[1])) for x, y in pts]

    def mat(self, prefix):
        return [[float(nums(self.text(f"#{prefix}{i}{j}"))[0]) for j in (1, 2)] for i in (1, 2)]

    def q_label(self):
        t = norm(self.page.locator("#tq").text_content())
        m = re.fullmatch(r"Q\((.*)\)", t)
        self.assertIsNotNone(m, f"Q のラベルの形が違う: {t!r}")
        return nums(m.group(1))

    # ---- 共通の確かめ ----
    def check_state(self, deg):
        t = sp.rad(sp.Integer(deg))
        Rt, Rm = R(t), R(-t)
        q = Rt * sp.Matrix(P)
        want_q = [float(q[0]), float(q[1])]
        self.assertEqual(self.text("#th"), str(deg), "θ の表示")
        # Q のラベル = R_θ P
        self.assertClose(self.q_label(), want_q, TOL, f"θ={deg} の Q の座標")
        # 行列の表示：R_θ と R_{−θ}（= (cosθ sinθ; −sinθ cosθ)）
        self.assertClose(sum(self.mat("a"), []), [float(e) for e in Rt], TOL, f"θ={deg} の Rθ")
        self.assertClose(sum(self.mat("b"), []), [float(e) for e in Rm], TOL, f"θ={deg} の R−θ")
        # 描いた Q：描いた P に R_θ を掛けたもの（px のまま。線形なので縮尺によらない）
        p_px = self.drawn("#pp")
        w = Rt * sp.Matrix(p_px)
        self.assertClose(self.drawn("#qq"), [float(w[0]), float(w[1])], 0.05, f"θ={deg} の描いた Q")
        # 原点から Q への線分の先が Q
        lq = self.lines("#lq")[0]
        o = self.origin()
        self.assertClose([lq["x1"], lq["y1"]], o, 0.01, "Q への線分の始点が原点")
        self.assertClose([lq["x2"] - o[0], -(lq["y2"] - o[1])], [float(w[0]), float(w[1])], 0.05, "Q への線分の終点")
        # 行きの弧：P から Q へ、半径 |OP| の円の上を反時計回りに θ だけ
        pts = self.to_math(path_points(self.page.locator("#arcF").get_attribute("d")))
        if deg < 1:
            self.assertEqual(pts, [], "θ = 0 で弧が描かれている")
        else:
            self.check_arc(pts, p_px, (float(w[0]), float(w[1])), math.radians(deg))
        self.assertEqual(norm(self.text("#msg")), "", "まだ戻していないのにメッセージが出ている")

    def check_arc(self, pts, start, end, sweep):
        """弧の点がすべて半径 |start| の円の上、始点 start、終点 end、角の変化が単調で合計 sweep（反時計回りが正）。"""
        r = math.hypot(*start)
        self.assertGreater(len(pts), 2)
        for x, y in pts:
            self.assertLess(abs(math.hypot(x, y) - r), 0.05, "弧の点が円の上に無い")  # d は小数 2 桁の px
        self.assertClose(pts[0], start, 0.02, "弧の始点")
        self.assertClose(pts[-1], end, 0.02, "弧の終点")
        angs = [math.atan2(y, x) for x, y in pts]
        steps = [math.remainder(b - a, 2 * math.pi) for a, b in zip(angs, angs[1:])]
        self.assertTrue(all(s * sweep >= -1e-6 for s in steps), "弧が向きを変えている")
        self.assertLess(abs(sum(steps) - sweep), 0.002, "弧の角の大きさ")

    # ---- テスト ----
    def test_textbook_values(self):
        # (R_θ)^{-1} = R_{−θ}、R_θ R_{−θ} = E（テストが使う行列そのものを確かめる）
        self.assertEqual(sp.simplify(R(th).inv() - R(-th)), sp.zeros(2))
        self.assertEqual(sp.simplify(R(th) * R(-th)), sp.eye(2))
        self.assertEqual(R(-th), sp.Matrix([[sp.cos(th), sp.sin(th)], [-sp.sin(th), sp.cos(th)]]))
        # 初期の θ = 60° の像は (1 − √3, 1 + √3)
        self.assertEqual(sp.simplify(R(sp.pi / 3) * sp.Matrix(P) - sp.Matrix([1 - sp.sqrt(3), 1 + sp.sqrt(3)])), sp.zeros(2, 1))

    def test_static_text_and_point_p(self):
        self.assertEqual(self.text("h1"), "Rθ のあと R-θ で元に戻る")
        self.assertIn("θ 回したあと -θ 回すと、必ず元の点に戻る", self.text(".pt"))
        body = self.body_text()
        self.assertIn("Rθ =", body)
        self.assertIn("R-θ = (Rθ)-1 =", body)
        self.assertIn("R-θ を施す", self.text("#bk"))
        self.assertEqual(norm(self.page.locator("#tp").text_content()), "P(2, 2)")
        # 描いた P が、方眼で (2, 2) の位置
        u = self.unit()
        self.assertClose(self.drawn("#pp"), [P[0] * u, P[1] * u], 0.01, "描いた P")
        lp = self.lines("#lp")[0]
        self.assertClose([lp["dx"], lp["dy"]], [P[0] * u, P[1] * u], 0.01, "O から P への線分")
        # 軌道の円の半径 = |OP|
        orb = self.attrs("#orb", ["r"])[0]["r"]
        self.assertClose([orb], [math.hypot(*P) * u], 0.01, "軌道の円の半径")

    def test_initial_state_is_60_degrees(self):
        self.assertEqual(self.page.locator("#sl").input_value(), "60")
        self.check_state(60)
        self.assertClose(self.q_label(), [1 - math.sqrt(3), 1 + math.sqrt(3)], TOL, "初期の Q")

    def test_image_and_matrices_at_many_angles(self):
        for deg in (0, 1, 30, 45, 90, 113, 135, 150, 179, 180):
            self.set_range("#sl", deg)
            with self.subTest(deg=deg):
                self.check_state(deg)

    def test_back_returns_exactly_to_p(self):
        for deg in (60, 0, 37, 90, 145, 180):
            if deg != 60:
                self.set_range("#sl", deg)
            q_before = self.drawn("#qq")
            self.click("#bk", wait_ms=1600)
            with self.subTest(deg=deg):
                p_px = self.drawn("#pp")
                # 戻った点（赤）が P に重なる
                self.assertClose(self.drawn("#qq"), p_px, 0.05, "戻した点の位置")
                # 薄い丸で Q の位置を残している
                self.assertTrue(self.page.locator("#gq").is_visible(), "Q の位置の目印が無い")
                self.assertClose(self.drawn("#gq"), q_before, 0.05, "Q の位置の目印")
                # メッセージ：R_{−θ}Q = (2.00, 2.00) = P と R_{−θ}R_θ = E
                m = norm(self.page.locator("#msg").inner_text())
                mm = re.search(r"R-θQ = \(([^)]*)\)", m)
                self.assertIsNotNone(mm, f"メッセージの形が違う: {m!r}")
                back = R(-sp.rad(deg)) * R(sp.rad(deg)) * sp.Matrix(P)
                self.assertClose(nums(mm.group(1)), [float(back[0]), float(back[1])], TOL, "R−θQ の座標")
                self.assertIn(") = P", m)
                self.assertIn("R-θRθ = E", m)
                # 戻りの弧：Q から P へ、同じ円の上を時計回りに θ
                pts = self.to_math(path_points(self.page.locator("#arcB").get_attribute("d")))
                if deg == 0:
                    # θ = 0：弧は無いか、長さ 0（同じ点だけ）。長さのある弧を描いていないことを確かめる
                    self.assertLess(max((math.hypot(x - pts[0][0], y - pts[0][1]) for x, y in pts), default=0.0), 1e-6,
                                    "θ = 0 なのに戻りの弧に長さがある")
                else:
                    self.check_arc(pts, q_before, p_px, -math.radians(deg))
                # 行きの弧は消える
                self.assertEqual(self.page.locator("#arcF").get_attribute("d"), "")

    def test_point_moves_on_the_circle_while_going_back(self):
        self.set_range("#sl", 120)
        p_px, q_px = self.drawn("#pp"), self.drawn("#qq")
        self.click("#bk", wait_ms=500)
        m = self.drawn("#qq")
        self.assertLess(abs(math.hypot(*m) - math.hypot(*p_px)), 0.05, "途中の点が円の上に無い")
        a = math.degrees(math.atan2(m[1], m[0]))
        lo, hi = math.degrees(math.atan2(p_px[1], p_px[0])), math.degrees(math.atan2(q_px[1], q_px[0]))
        self.assertTrue(lo - 0.5 <= a <= hi + 0.5, f"途中の点が P と Q の間に無い（{a}°）")
        self.assertEqual(norm(self.text("#msg")), "", "戻りきる前にメッセージが出ている")

    def test_slider_after_going_back_starts_over(self):
        self.click("#bk", wait_ms=1600)
        self.set_range("#sl", 75)
        self.check_state(75)
        self.assertFalse(self.page.locator("#gq").is_visible(), "前の Q の目印が残っている")
        self.assertEqual(self.page.locator("#arcB").get_attribute("d"), "")


if __name__ == "__main__":
    unittest.main()
