"""S31-1「e^(iθ) は単位円上を回る」：オイラーの公式 (C.4) e^(iθ) = cos θ + i sin θ と、例題C.3(1) e^(πi) = −1。
スライダーで θ を 0 から 2π まで動かし、単位円上の点・原点からの矢印・垂線・偏角の扇形と、θ と e^(iθ) の値を表示する図。
期待する値は、画面の θ（π の分数）から Python（fractions・math）で cos θ, sin θ を計算する。

検査していないこと：
- 文字の位置（「θ」「cos θ」「sin θ」のラベルが扇形・垂線のそばにあるか）：位置そのものは検査しない決まりのため。
  ラベルの文字と、出ている・消えている（垂線と同じ）ことだけを確かめる。目盛の 1, −1, i, −i は、原点のどちら側にあるかだけ見る。
- θ = π のとき点が大きくなること・色：見た目だけで、数学の内容ではないため。
- ボタンを押したあとの途中の動き（0.5 秒のアニメーション）：途中は通り道で、着いた状態（θ = π）だけを確かめる。
- オイラーの公式の級数による説明（教科書の【注】）：図に出ていないため。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

from harness import FigureCase, norm, nums

EULER_PI = complex(math.cos(math.pi), math.sin(math.pi))  # 例題C.3(1)：e^(πi) = cos π + i sin π

MUTATIONS = [
    ("点の縦の位置を cos θ にする", "dot.setAttribute('cx', px); dot.setAttribute('cy', py);",
     "dot.setAttribute('cx', px); dot.setAttribute('cy', Y(c));"),
    ("表示の実部に sin θ を出す", "cs.replace('-', '−')", "ss.replace('-', '−')"),
    ("θ の値を表示の 2 倍にする", "var th = k * Math.PI / 36;", "var th = k * Math.PI / 18;"),
    ("e^(πi) = −1 の強調を θ = π/2 で出す", "var isPi = (k === 36);", "var isPi = (k === 18);"),
    ("強調の式を e^(πi) = 1 にする", "<p id=\"euler\">e<sup>πi</sup> = −1</p>", "<p id=\"euler\">e<sup>πi</sup> = 1</p>"),
    ("見るポイントの値を 1 にする", "θ = π で −1</p>", "θ = π で 1</p>"),
    ("虚軸の目盛 i と −i を入れ替える", "[[1, '1', 'i'], [-1, '−1', '−i']]", "[[1, '1', '−i'], [-1, '−1', 'i']]"),
    ("扇形の終わりの向きを逆にする", "ey = CY - R * Math.sin(th)", "ey = CY + R * Math.sin(th)"),
    ("虚軸への垂線を途中で止める", "hLine.setAttribute('x2', X(0));", "hLine.setAttribute('x2', X(0.3));"),
    ("ボタンの行き先を π からずらす", "Math.round(36 / 72 * 628)", "Math.round(35 / 72 * 628)"),
]

_THETA = re.compile(r"^θ = (?:0|(\d*)π(?:/(\d+))?)$")
_VALUE = re.compile(r"=\s*(-?\d+\.\d{3})\s*([+-])\s*(\d+\.\d{3})\s*i$")


def theta_of(label: str) -> Fraction:
    """「θ = 5π/36」などを、π を単位とした分数に。"""
    m = _THETA.match(label)
    if not m:
        raise AssertionError(f"θ の表示が π の分数になっていない: {label!r}")
    if m.group(0) == "θ = 0":
        return Fraction(0)
    return Fraction(int(m.group(1) or 1), int(m.group(2) or 1))


class S31(FigureCase):
    FID = "S31-1"
    SETTLE_MS = 40  # input で同期して描き直す図なので短くてよい

    # ---- 読む ----
    def frame(self):
        """原点（実軸と虚軸の交点）と 1 の長さ（単位円の半径）。viewBox の単位。"""
        axes = [l for l in self.lines("#fig line") if l["stroke"] == "#111111"]
        hor = max((l for l in axes if l["y1"] == l["y2"]), key=lambda l: abs(l["dx"]))
        ver = max((l for l in axes if l["x1"] == l["x2"]), key=lambda l: abs(l["dy"]))
        ox, oy = ver["x1"], hor["y1"]
        circ = self.attrs('#fig circle[fill="none"]', ["cx", "cy", "r"])
        self.assertEqual(len(circ), 1, "単位円が 1 つでない")
        c = circ[0]
        self.assertClose([c["cx"], c["cy"]], [ox, oy], 0.01, "単位円の中心が原点")
        return ox, oy, c["r"]

    def to_math(self, x, y, frame):
        ox, oy, u = frame
        return (x - ox) / u, -(y - oy) / u

    def readout(self):
        """画面の θ（π の分数）と、表示の実部・虚部。"""
        th = theta_of(self.text("#out1"))
        m = _VALUE.search(self.text("#out2"))
        self.assertIsNotNone(m, f"e^(iθ) の値が読めない: {self.text('#out2')!r}")
        re_, sign, im = float(m.group(1)), m.group(2), float(m.group(3))
        return th, re_, (im if sign == "+" else -im)

    def euler_visible(self) -> bool:
        return self.page.locator("#euler").evaluate("e => getComputedStyle(e).visibility") == "visible"

    def check_state(self, slider=None):
        """今の状態で、表示の値と描いた点・矢印・垂線・扇形が、画面の θ の cos θ, sin θ と一致するか。"""
        th, re_, im = self.readout()
        t = float(th) * math.pi
        c, s = math.cos(t), math.sin(t)
        if slider is not None:
            # スライダーの値は θ×100（最大 628 ≒ 2π）。π/36 刻みに丸めるので、ずれは π/72 まで（＋ 628 と 2π の差 0.01）
            self.assertLessEqual(abs(t - slider / 100), math.pi / 72 + 0.01, f"スライダー {slider} と θ = {th}π")
        # 表示は小数 3 桁：丸めの幅 0.0005 に、計算の誤差の分を少し足す
        self.assertClose([re_, im], [c, s], 0.0006, f"θ = {th}π の e^(iθ) の表示")
        fr = self.frame()
        # 点：(cos θ, sin θ) の位置で、単位円上（座標は小数のまま書かれるので、1 px = 1/105 未満の誤差で比べる）
        dot = self.attrs('#fig circle[fill="#c00000"]', ["cx", "cy"])
        self.assertEqual(len(dot), 1)
        px, py = self.to_math(dot[0]["cx"], dot[0]["cy"], fr)
        self.assertClose([px, py], [c, s], 0.005, f"θ = {th}π の点の位置")
        self.assertAlmostEqual(math.hypot(px, py), 1, delta=0.005, msg="点が単位円上にない")
        # 矢印：原点から出て、点の向きに伸び、円の内側で止まる（矢じりの分だけ手前）
        ar = [l for l in self.lines("#fig line") if l["stroke"] == "#c00000"]
        self.assertEqual(len(ar), 1)
        a = ar[0]
        self.assertClose([a["x1"], a["y1"]], fr[:2], 0.01, "矢印の始点が原点")
        alen = math.hypot(a["dx"], a["dy"])
        self.assertLess(abs(a["dx"] * s - a["dy"] * c) / alen, 0.01, "矢印が点の向きでない")
        self.assertGreater(a["dx"] * c + a["dy"] * s, 0, "矢印が点と逆向き")
        self.assertLess(alen, fr[2])
        # 矢じりの先（最初の頂点）も点の向き
        pts = nums(self.page.locator("#fig polygon").first.get_attribute("points"))
        hx, hy = self.to_math(pts[0], pts[1], fr)
        self.assertLess(abs(hx * s - hy * c) / math.hypot(hx, hy), 0.01, "矢じりが点の向きでない")
        self.assertGreater(hx * c + hy * s, 0.8)
        # 垂線（点線）：点から実軸へ真下・真上に、虚軸へ真横に
        v, h = self.lines('#fig line[stroke-dasharray="4 4"]')
        self.assertClose([v["x1"], v["y1"], v["x2"], v["y2"]], [dot[0]["cx"], dot[0]["cy"], dot[0]["cx"], fr[1]], 0.01, "実軸への垂線")
        self.assertClose([h["x1"], h["y1"], h["x2"], h["y2"]], [dot[0]["cx"], dot[0]["cy"], fr[0], dot[0]["cy"]], 0.01, "虚軸への垂線")
        labels = {t: o for t, o in zip(self.svg_text("#fig"),
                                       self.attrs("#fig text", ["opacity"]))}
        if abs(s) > 0.05:
            self.assertEqual(v["opacity"], 1, "実軸への垂線が消えている")
            self.assertEqual(labels["sin θ"]["opacity"], 1, "sin θ のラベルが消えている")
        if abs(c) > 0.05:
            self.assertEqual(h["opacity"], 1, "虚軸への垂線が消えている")
            self.assertEqual(labels["cos θ"]["opacity"], 1, "cos θ のラベルが消えている")
        # 偏角の扇形：原点から実軸の正の向きへ、反時計回りに θ まで
        self.check_sector(th, fr)
        # e^(πi) = −1 の強調は θ = π のときだけ
        self.assertEqual(self.euler_visible(), th == 1, f"θ = {th}π で強調の表示が {self.euler_visible()}")
        return th, re_, im

    def check_sector(self, th: Fraction, fr):
        sec = self.page.locator("#fig path").first
        if th == 0:
            self.assertEqual(float(sec.get_attribute("opacity")), 0, "θ = 0 で扇形が出ている")
            return
        self.assertEqual(float(sec.get_attribute("opacity")), 1)
        d = sec.get_attribute("d")
        if th == 2:  # 一周：円になる（2 つの弧で原点のまわりを回る）
            self.assertEqual(d.count("A"), 2, "θ = 2π で一周の扇形でない")
            return
        m = re.match(r"M ([\d.-]+) ([\d.-]+) L ([\d.-]+) ([\d.-]+) A ([\d.-]+) ([\d.-]+) 0 ([01]) ([01]) ([\d.e-]+) ([\d.e-]+) Z", d)
        self.assertIsNotNone(m, f"扇形の形が読めない: {d}")
        g = [float(x) for x in m.groups()]
        self.assertClose(g[0:2], fr[:2], 0.01, "扇形の中心が原点")
        sx, sy = self.to_math(g[2], g[3], fr)
        ex, ey = self.to_math(g[8], g[9], fr)
        self.assertAlmostEqual(sy, 0, delta=1e-6, msg="扇形が実軸から始まらない")
        self.assertGreater(sx, 0, "扇形が実軸の正の向きから始まらない")
        t = float(th) * math.pi
        self.assertClose([ex / math.hypot(ex, ey), ey / math.hypot(ex, ey)], [math.cos(t), math.sin(t)], 0.005, "扇形の終わりの向き")
        self.assertEqual(int(g[6]), 1 if t > math.pi else 0, "扇形の弧の大小")
        self.assertEqual(int(g[7]), 0, "扇形が反時計回りでない（SVG の sweep 0 = 画面で反時計回り）")

    # ---- テスト ----
    def test_textbook_values(self):
        # 例題C.3(1)：e^(πi) = −1
        self.assertAlmostEqual(EULER_PI.real, -1, places=12)
        self.assertAlmostEqual(EULER_PI.imag, 0, places=12)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("eiθ は単位円上を回る", body)
        self.assertIn("見るポイント：eiθ の実部が cos θ、虚部が sin θ ／ θ = π で -1", body)
        self.assertIn("eiθ = cos θ + i sin θ =", self.text("#out2"))
        # 強調の式は例題C.3(1) の値
        self.assertEqual(self.page.locator("#euler").evaluate("e => e.textContent").replace("−", "-").replace(" ", ""),
                         f"eπi={int(EULER_PI.real)}")
        self.assertIn("θ（0 から 2π）", body)
        self.assertIn("θ = π へ移動", body)
        for lab in ("実軸", "虚軸", "θ", "cos θ", "sin θ"):
            self.assertIn(lab, self.svg_text("#fig"))

    def test_axis_ticks(self):
        ox, oy, u = self.frame()
        texts = self.attrs("#fig text", ["x", "y"])
        labs = dict(zip(self.svg_text("#fig"), texts))
        # 1 と −1 の目盛は実軸上の ±1 の位置（目盛の線）で、文字はその側にある
        ticks = [l for l in self.lines("#fig line") if l["stroke"] == "#111111" and math.hypot(l["dx"], l["dy"]) < 20]
        on_real = sorted(round((l["x1"] - ox) / u, 3) for l in ticks if l["x1"] == l["x2"])
        on_imag = sorted(round(-(l["y1"] - oy) / u, 3) for l in ticks if l["y1"] == l["y2"])
        self.assertEqual(on_real, [-1, 1])
        self.assertEqual(on_imag, [-1, 1])
        self.assertGreater(labs["1"]["x"], ox)
        self.assertLess(labs["-1"]["x"], ox)
        # i は虚軸の上（正）、−i は下（負）
        self.assertLess(labs["i"]["y"], oy)
        self.assertGreater(labs["-i"]["y"], oy)

    def test_initial_state_is_pi_over_4(self):
        th, re_, im = self.check_state(slider=79)
        self.assertEqual(th, Fraction(1, 4))
        self.assertEqual((re_, im), (round(math.sqrt(2) / 2, 3),) * 2)

    def test_slider_many_angles(self):
        seen = set()
        for v in (0, 1, 30, 79, 120, 157, 200, 262, 300, 313, 314, 315, 350, 400, 471, 500, 550, 600, 627, 628):
            self.set_range("#sl", v)
            with self.subTest(slider=v):
                th, _, _ = self.check_state(slider=v)
                seen.add(th)
        # 両端は 0 と 2π
        self.assertIn(Fraction(0), seen)
        self.assertIn(Fraction(2), seen)

    def test_special_angles(self):
        # 実軸・虚軸上の点：θ = 0, π/2, π, 3π/2, 2π で (1,0), (0,1), (−1,0), (0,−1), (1,0)
        want = {Fraction(0): (1, 0), Fraction(1, 2): (0, 1), Fraction(1): (-1, 0), Fraction(3, 2): (0, -1), Fraction(2): (1, 0)}
        for th0, (c, s) in want.items():
            self.set_range("#sl", round(float(th0) * 314))
            with self.subTest(theta=th0):
                th, re_, im = self.check_state()
                self.assertEqual(th, th0)
                self.assertEqual((re_, im), (float(c), float(s)))
                self.assertNotIn("-0.000", self.text("#out2"))

    def test_button_goes_to_pi(self):
        self.set_range("#sl", 500)
        self.assertFalse(self.euler_visible())
        self.click("#btn", wait_ms=900)
        th, re_, im = self.check_state()
        self.assertEqual(th, 1, "ボタンで θ = π に着かない")
        # 例題C.3(1)：e^(πi) = −1（点は実軸上の −1）
        self.assertClose([re_, im], [EULER_PI.real, EULER_PI.imag], 0.0006, "θ = π の値")
        self.assertTrue(self.euler_visible())
        self.assertIn("-1.000 + 0.000 i", self.text("#out2"))


if __name__ == "__main__":
    unittest.main()
