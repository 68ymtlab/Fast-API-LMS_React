"""S42-1「差は一定、遠くでは漸近線へ」：双曲線の標準形 (B.3) x²/a² − y²/b² = 1 と漸近線 (B.5) y = ±(b/a)x を、
a = 3, b = 4（c = √(a²+b²) = 5）で描いた図。右の枝の上の点 P を動かし、PF'・PF・|PF' − PF| を表示する。
期待する値は、a, b から Python で計算する（焦点 (±c, 0)、差 2a、曲線の式、漸近線の傾き ±b/a）。

描いた座標は、図の軸（原点）と目盛り（±10）から数学の座標に直して比べる（縮尺によらない）。

検査していないこと：
- 「遠くへ行くと漸近線に重なっていく」の見た目そのもの（重なって見えるか）は人の目の判断なので、
  代わりに「P と漸近線の縦の隔たり（数学の単位）が、P が遠くへ行くほど小さくなる」ことと、
  隔たりの線の端が漸近線の上にあることを確かめる。
- ラベル（P・PF・PF'・漸近線・隔たり）の置き場所。重ならない位置を選ぶ配置の工夫で、数学の内容ではない。
- 点 P を枝の上の「最も近い点」に吸着させる計算の精度（P が枝の上にあること・ねらった点の近くに来ることは確かめる）。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

from harness import FigureCase, norm, num

A_, B_ = 3, 4  # 本文 (B.3) の a, b（この図の例）
C_ = math.isqrt(A_ * A_ + B_ * B_)  # c = √(a²+b²)
assert C_ * C_ == A_ * A_ + B_ * B_  # c = 5 はちょうど整数
DIFF = 2 * A_  # |PF' − PF| = 2a
SLOPE = Fraction(B_, A_)  # 漸近線の傾き b/a

MUTATIONS = [
    ("焦点の c を変える", "var a=3,b=4,c=5;", "var a=3,b=4,c=6;"),
    ("P の y 座標の式を変える（P が曲線から外れる）", "var x=a*Math.cosh(t), y=b*Math.sinh(t);", "var x=a*Math.cosh(t), y=a*Math.sinh(t);"),
    ("描く曲線の y を変える", "sy(b*Math.sinh(t))", "sy(a*Math.sinh(t))"),
    ("漸近線の傾きを変える", "[[sx(-12),sy(-16)],[sx(12),sy(16)]]", "[[sx(-12),sy(-16)],[sx(11),sy(16)]]"),
    ("差の表示の式を変える", "d3.textContent=Math.abs(PF1-PF2).toFixed(2);", "d3.textContent=Math.abs(PF1-PF2+0.1).toFixed(2);"),
    ("PF の表示を PF' にする", "d2.textContent=PF2.toFixed(2);", "d2.textContent=PF1.toFixed(2);"),
    ("画面の曲線の式を変える", "x²/9 − y²/16 = 1<br>", "x²/16 − y²/9 = 1<br>"),
    ("画面の漸近線の式を変える", "漸近線（点線）：y = (4/3)x", "漸近線（点線）：y = (3/4)x"),
    ("焦点のラベルを変える", "txt('F(5, 0)')", "txt('F(4, 0)')"),
    ("隔たりの線の行き先を変える", "ya=sg*(b/a)*x", "ya=sg*(a/b)*x"),
    ("左の焦点の点の位置を変える", "'<circle cx=\"'+sx(-c)+'\"", "'<circle cx=\"'+sx(-c-1)+'\""),
]


def on_curve(x: float, y: float) -> float:
    """x²/a² − y²/b² − 1（曲線の上なら 0）。"""
    return x * x / A_ ** 2 - y * y / B_ ** 2 - 1


class S42(FigureCase):
    FID = "S42-1"

    # ---- 座標 ----
    def frame(self):
        """軸の交点（原点）と、目盛り ±10 の間隔から、1 単位の長さ（viewBox の単位）。"""
        ls = self.lines("#axes line")
        long_ = [l for l in ls if math.hypot(l["dx"], l["dy"]) > 100]
        xaxis = [l for l in long_ if l["dy"] == 0][0]
        yaxis = [l for l in long_ if l["dx"] == 0][0]
        ox, oy = yaxis["x1"], xaxis["y1"]
        xt = sorted(l["x1"] for l in ls if l["dx"] == 0 and math.hypot(l["dx"], l["dy"]) < 20)
        yt = sorted(l["y1"] for l in ls if l["dy"] == 0 and math.hypot(l["dx"], l["dy"]) < 20)
        self.assertEqual((len(xt), len(yt)), (2, 2), "目盛り ±10 が x・y に 2 本ずつ")
        ux, uy = (xt[1] - xt[0]) / 20, (yt[1] - yt[0]) / 20
        self.assertAlmostEqual(ux, uy, 6, "x と y で 1 単位の長さが違う")
        self.assertAlmostEqual(xt[0] + xt[1], 2 * ox, 6, "x の目盛りが原点について対称でない")
        self.assertAlmostEqual(yt[0] + yt[1], 2 * oy, 6, "y の目盛りが原点について対称でない")
        self.O, self.u = (ox, oy), ux
        return self.O, self.u

    def m(self, vx, vy):
        """viewBox の座標 → 数学の座標。"""
        return ((vx - self.O[0]) / self.u, (self.O[1] - vy) / self.u)

    def v(self, x, y):
        """数学の座標 → viewBox の座標。"""
        return (self.O[0] + x * self.u, self.O[1] - y * self.u)

    def path_pts(self, sel):
        d = self.page.locator(sel).first.get_attribute("d")
        ns = [float(t) for t in re.findall(r"-?\d+(?:\.\d+)?", d)]
        return [self.m(ns[i], ns[i + 1]) for i in range(0, len(ns), 2)]

    def state(self):
        """P（数学の座標）、画面の PF'・PF・差、描いた 2 本の線分の端（数学の座標）。"""
        # 動いている途中でも読めるように、1 回の呼び出しで全部読む（別々に読むと、コマをまたいで食い違う）
        r = self.page.evaluate("""() => {
            const q = s => document.querySelector(s), a = (e, n) => +e.getAttribute(n);
            const seg = s => { const e = q(s); return [a(e, 'x1'), a(e, 'y1'), a(e, 'x2'), a(e, 'y2')]; };
            return {P: [a(q('#P'), 'cx'), a(q('#P'), 'cy')], d: ['#d1', '#d2', '#d3'].map(s => q(s).textContent),
                    segFp: seg('#segFp'), segF: seg('#segF')};
        }""")
        P = self.m(*r["P"])
        d1, d2, d3 = (num(norm(t)) for t in r["d"])
        segs = {"#" + k: (self.m(*r[k][:2]), self.m(*r[k][2:])) for k in ("segFp", "segF")}
        return P, (d1, d2, d3), segs

    def check_state(self, where: str):
        """どの状態でも成り立つこと：P は曲線の右の枝の上、線分は焦点から P へ、表示の距離が P の位置と合い、差は 2a。"""
        P, (d1, d2, d3), segs = self.state()
        x, y = P
        with self.subTest(where=where, P=P):
            # P の座標は丸めていない（小数の誤差だけ）
            self.assertLess(abs(on_curve(x, y)), 1e-6, "P が曲線 x²/9 − y²/16 = 1 の上にない")
            self.assertGreater(x, 0, "P が右の枝にない")
            # 描いた線分：F'(−c,0)→P と F(c,0)→P
            self.assertClose([*segs["#segFp"][0], *segs["#segFp"][1]], [-C_, 0, x, y], 1e-6, "線分 F'P")
            self.assertClose([*segs["#segF"][0], *segs["#segF"][1]], [C_, 0, x, y], 1e-6, "線分 FP")
            # 表示は小数 2 桁：丸めの幅 0.005（P の座標の誤差は 1e-6 以下）
            pf1, pf2 = math.hypot(x + C_, y), math.hypot(x - C_, y)
            self.assertClose([d1, d2], [pf1, pf2], 0.0051, "PF', PF の表示")
            self.assertClose(d3, DIFF, 0.0051, "|PF' − PF| の表示が 2a = 6 でない")
            self.assertClose(d3, abs(d1 - d2), 0.011, "差の表示が PF' と PF の表示の差でない")
            self.assertGreater(d1, d2, "右の枝では PF' > PF")
        return P

    def gap_info(self):
        """隔たりの線（P と同じ x で、漸近線までの縦の線）と、その横のラベル。"""
        g = self.attrs("#gap", ["x1", "y1", "x2", "y2", "visibility"])[0]
        labels = self.svg_text("#labels")
        return g, labels

    def drag_to(self, x, y):
        """図の中の数学の点 (x, y) を押して離す（P はその点に最も近い枝の上の点へ）。"""
        pt = self.svg_to_page("#fig", *self.v(x, y))
        self.drag(pt, pt, steps=1)

    # ---- テスト ----
    def test_textbook_values(self):
        # c² = a² + b²、焦点の間の距離 2c > 差 2a（双曲線になる条件 c > a > 0）
        self.assertEqual(C_, 5)
        self.assertGreater(C_, A_)
        # 頂点 (a, 0) で PF' − PF = (a + c) − (c − a) = 2a
        self.assertEqual((A_ + C_) - (C_ - A_), DIFF)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("差は一定、遠くでは漸近線へ", body)
        self.assertIn("見るポイント：差 |PF' - PF| は一定のまま、遠くへ行くと漸近線に重なっていく", body)
        self.assertIn(f"x²/{A_ ** 2} - y²/{B_ ** 2} = 1", body)
        # 2 本の式の間の区切りは全角のコンマ「，」
        self.assertIn(f"y = ({SLOPE})x ， y = -({SLOPE})x", body)
        self.assertIn("|PF' - PF| =", body)
        labels = self.svg_text("#labels")
        self.assertIn(f"F({C_}, 0)", labels)
        self.assertIn(f"F'(-{C_}, 0)", labels)

    def test_foci_are_at_plus_minus_c(self):
        self.frame()
        dots = self.attrs("#dots circle", ["cx", "cy"])
        got = sorted(self.m(d["cx"], d["cy"]) for d in dots)
        self.assertEqual(len(got), 2)
        # 円の中心は丸めていない
        self.assertClose([*got[0], *got[1]], [-C_, 0, C_, 0], 1e-6, "焦点の位置")

    def test_drawn_branches_satisfy_the_equation(self):
        self.frame()
        for sel, sign in (("#hypR", 1), ("#hypL", -1)):
            pts = self.path_pts(sel)
            with self.subTest(branch=sel):
                self.assertGreater(len(pts), 50)
                for x, y in pts:
                    # 座標は小数 2 桁（誤差 0.005 / 約 10 = 0.0005 単位）。|y| ≤ 16 で式の傾きは 5 以下 → 0.0025、余裕をみて 0.01
                    self.assertLess(abs(on_curve(x, y)), 0.01, f"曲線の点 ({x:.3f}, {y:.3f}) が式を満たさない")
                    self.assertGreater(sign * x, 0, "枝が y 軸の反対側にはみ出している")
                ys = [y for _, y in pts]
                # 方眼（±16）の上下の端近くまで描いてある（遠くで漸近線に近づくのが見える）
                self.assertGreater(max(ys), 15)
                self.assertLess(min(ys), -15)
                # 頂点 (±a, 0) を通る
                self.assertLess(min(abs(x - sign * A_) + abs(y) for x, y in pts), 0.05)

    def test_asymptotes_are_y_equals_plus_minus_b_over_a_x(self):
        self.frame()
        slopes = []
        for sel in ("#asy1", "#asy2"):
            (x1, y1), (x2, y2) = self.path_pts(sel)
            with self.subTest(sel=sel):
                # 原点を通る：2 端と原点が同じ直線上（座標は小数 2 桁）
                self.assertLess(abs(x1 * y2 - x2 * y1) / math.hypot(x2 - x1, y2 - y1), 0.01, "漸近線が原点を通らない")
                self.assertGreater(math.hypot(x2 - x1, y2 - y1), 25, "漸近線が短すぎる")
                slopes.append((y2 - y1) / (x2 - x1))
        # 傾きは 2 桁の座標から：誤差は 0.001 程度
        self.assertClose(sorted(slopes), [-float(SLOPE), float(SLOPE)], 0.002, "漸近線の傾き")

    def test_initial_state(self):
        self.frame()
        P = self.check_state("最初")
        self.assertGreater(P[1], 0, "最初の P は上半分（表示の例）")
        self.assertEqual(norm(self.text("#go")), "遠方へ動かす")

    def test_vertex(self):
        # 頂点 (a, 0) の近くを押すと P は頂点：PF' = a + c = 8, PF = c − a = 2
        self.frame()
        self.drag_to(1, 0)
        P = self.check_state("頂点")
        self.assertClose(P, [A_, 0], 0.05, "頂点の P")
        P, (d1, d2, d3), _ = self.state()
        self.assertClose([d1, d2, d3], [A_ + C_, C_ - A_, DIFF], 0.006, "頂点での表示")

    def test_drag_along_the_branch(self):
        self.frame()
        for t in (0.3, -0.45, 0.9, -1.2, 1.6, -1.9, 1.95):
            want = (A_ * math.cosh(t), B_ * math.sinh(t))  # 右の枝の上の点
            self.drag_to(*want)
            P = self.check_state(f"t={t}")
            with self.subTest(t=t):
                self.assertClose(P, want, 0.1, "押した点に P が来ていない")

    def test_gap_to_asymptote_shrinks_far_away(self):
        self.frame()
        prev = None
        for t in (0.4, 0.8, 1.2, 1.6, 2.0, -0.4, -1.2, -2.0):
            x0 = A_ * math.cosh(t)
            self.drag_to(x0, B_ * math.sinh(t))
            P = self.check_state(f"t={t}")
            x, y = P
            sg = 1 if y >= 0 else -1
            # 同じ x での漸近線の y と P の y の差（数学の単位）
            gap = abs(sg * float(SLOPE) * x - y)
            g, labels = self.gap_info()
            with self.subTest(t=t):
                if g.get("visibility") != "hidden":
                    # 隔たりの線：P と同じ x の縦の線で、端は同じ側の漸近線 y = ±(4/3)x の上
                    gx1, gy1 = self.m(g["x1"], g["y1"])
                    gx2, gy2 = self.m(g["x2"], g["y2"])
                    self.assertClose([gx1, gx2], [x, x], 1e-6, "隔たりの線が P の真上（真下）にない")
                    self.assertClose(gy2, sg * float(SLOPE) * x, 1e-6, "隔たりの線の端が漸近線の上にない")
                    self.assertIn("隔たり", labels)
                else:
                    # 線を出さないのは、隔たりが P の点の大きさほどに小さいときだけ
                    self.assertIn("ほぼ重なる", labels)
                    self.assertLess(gap, 1.5, "隔たりが大きいのに「ほぼ重なる」")
                if t > 0 and prev is not None:
                    self.assertLess(gap, prev, "遠くへ行ったのに隔たりが小さくならない")
            if t > 0:
                prev = gap
            if t == -0.4:  # 下半分でも：|t| が大きいほど隔たりが小さい
                prev_low = gap
            if t == -2.0:
                self.assertLess(gap, prev_low)

    def test_button_far_and_back(self):
        self.frame()
        P0 = self.check_state("最初")
        self.click("#go", wait_ms=500)
        self.check_state("動いている途中")
        self.page.wait_for_timeout(900)
        P1 = self.check_state("遠方")
        self.assertGreater(P1[0], 10, "遠方へ動いていない")
        self.assertEqual(norm(self.text("#go")), "手前に戻す")
        # 遠方では漸近線との隔たりが、最初よりずっと小さい
        gap0 = abs(float(SLOPE) * P0[0] - P0[1])
        gap1 = abs(float(SLOPE) * P1[0] - P1[1])
        self.assertLess(gap1, gap0 / 2)
        self.click("#go", wait_ms=1400)
        P2 = self.check_state("戻した")
        self.assertClose(P2, P0, 1e-6, "戻すと最初の P に戻る")
        self.assertEqual(norm(self.text("#go")), "遠方へ動かす")


if __name__ == "__main__":
    unittest.main()
