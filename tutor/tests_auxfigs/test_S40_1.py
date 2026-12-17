"""S40-1「焦点と準線から等距離」：放物線の標準形 (B.1) y² = 4px（焦点 F(p, 0)、準線 x = −p）。
p をスライダーで、曲線上の点 P をドラッグで動かし、PF と PH の長さが等しいことを見せる図。
期待する値は、p と、描いた P の y 座標から Python で計算する（x = y²/(4p)、PF = √((x−p)² + y²)、PH = x + p）。
座標の目盛り（1 単位の長さと原点）は、x 軸・y 軸に描いた目盛りの線から読む。

検査していないこと：
- 「等しいときは同じ色の目印」（線分の中ほどの二重の短い線）：PF と PH の両方に常に描く飾りで、数学の値を持たないため。
- 放物線の描く範囲（x ≤ 7 に収める切り方）：画面に収めるための描き方で、数学の主張ではないため。
- 色・文字の位置（決まりにより）。
"""
from __future__ import annotations

import math
import re
import unittest
from fractions import Fraction

from harness import FigureCase, norm, num, nums

P_INIT = Fraction(1)  # 計画のスライダーの初期値 p = 1
P_VALUES = [Fraction(1, 2), Fraction(3, 4), Fraction(1), Fraction(27, 20), Fraction(2)]  # 両端 0.5・2 と途中
Y_TARGETS = [3, -2.5, 0, 1.2, -4.5]  # P を動かす先の y（範囲の外は図が曲線の端に止める）

MUTATIONS = [
    ("放物線の式を y² = 2px にする", "x=y*y/(4*p);", "x=y*y/(2*p);"),
    ("P を曲線から外す", "var P={x:py*py/(4*p), y:py}", "var P={x:py*py/(2*p), y:py}"),
    ("焦点の位置を (2p, 0) にする", "F={x:p,y:0}", "F={x:2*p,y:0}"),
    ("垂線の足 H を x 軸の上にする", "H={x:-p,y:py}", "H={x:-p,y:0}"),
    ("PH の長さの式を |x − p| にする", "var PH=Math.abs(P.x-H.x);", "var PH=Math.abs(P.x+H.x);"),
    ("準線を x = −2p に描く", "x1:sx(-p),y1:sy(-5),x2:sx(-p),y2:sy(5)", "x1:sx(-2*p),y1:sy(-5),x2:sx(-2*p),y2:sy(5)"),
    ("焦点のラベルの符号を変える", "txt('F('+num(p)+', 0)'", "txt('F('+num(-p)+', 0)'"),
    ("準線のラベルの符号を変える", "'x = '+num(-p)", "'x = '+num(p)"),
    ("画面の式の表示を変える", '<span class="eq">y² = 4px</span>', '<span class="eq">y² = 2px</span>'),
    ("p の表示を変える", "textContent=p.toFixed(2);", "textContent=(2*p).toFixed(2);"),
]


class S40(FigureCase):
    FID = "S40-1"

    # ---- 描いた座標を数学の座標へ ----
    def frame(self):
        """x 軸・y 軸の目盛りの線から、原点（viewBox）と 1 単位の長さ（x 方向・y 方向）を読む。"""
        ls = self.attrs("#axes line", ["x1", "y1", "x2", "y2"])
        xaxis = [l for l in ls if l["y1"] == l["y2"] and abs(l["x2"] - l["x1"]) > 100][0]
        yaxis = [l for l in ls if l["x1"] == l["x2"] and abs(l["y2"] - l["y1"]) > 100][0]
        ox, oy = yaxis["x1"], xaxis["y1"]
        xt = sorted(l["x1"] for l in ls if l["x1"] == l["x2"] and abs(l["y2"] - l["y1"]) < 10)
        yt = sorted(l["y1"] for l in ls if l["y1"] == l["y2"] and abs(l["x2"] - l["x1"]) < 10)
        # x の目盛りは −2..6（0 を除く）の 1 きざみ、y の目盛りは −4..4（0 を除く）の 2 きざみ
        self.assertEqual(len(xt), 8, "x の目盛りの数")
        self.assertEqual(len(yt), 4, "y の目盛りの数")
        ux = (xt[-1] - xt[0]) / 8
        uy = (yt[-1] - yt[0]) / 8
        for t in xt:
            k = (t - ox) / ux
            self.assertLess(abs(k - round(k)), 1e-6, "x の目盛りが整数の位置にない")
        for t in yt:
            k = (oy - t) / uy
            self.assertLess(abs(k - round(k)), 1e-6, "y の目盛りが整数の位置にない")
        self.assertLess(abs(ux - uy), 1e-6, "x と y の縮尺が違う（長さの比較ができない）")
        return ox, oy, ux

    def to_math(self, fr, X, Y):
        ox, oy, u = fr
        return (X - ox) / u, (oy - Y) / u

    def drawn(self):
        """描いた P・F・H（数学の座標）、PF・PH の線分、準線、放物線の点。"""
        fr = self.frame()
        cs = self.attrs("#pts circle", ["cx", "cy", "r", "fill"])
        P = [c for c in cs if c["fill"] == "#cc2222" and c["r"] < 10][0]
        F = [c for c in cs if c["fill"] == "#111"][0]
        H = [c for c in cs if c["fill"] == "#157f3b"][0]
        segs = self.lines("#segs > line")
        pf = [s for s in segs if s["stroke"] == "#0b5cc4"][0]
        ph = [s for s in segs if s["stroke"] == "#157f3b"][0]
        d = self.attrs("#dir line", ["x1", "y1", "x2", "y2"])[0]
        path = self.page.locator("#para").get_attribute("d")
        curve = [self.to_math(fr, float(a), float(b)) for a, b in re.findall(r"(-?[\d.]+) (-?[\d.]+)", path)]
        return dict(fr=fr, P=self.to_math(fr, P["cx"], P["cy"]), F=self.to_math(fr, F["cx"], F["cy"]),
                    H=self.to_math(fr, H["cx"], H["cy"]), pf=pf, ph=ph, dir=d, curve=curve)

    def readout(self):
        return num(self.text("#rp")), num(self.text("#rf")), num(self.text("#rh"))

    def move_p_to(self, y):
        """P の高さを y に（図は押した縦の位置で P を決める）。"""
        ox, oy, u = self.frame()
        start = self.svg_to_page("#sv", ox + 3 * u, oy)
        end = self.svg_to_page("#sv", ox + 3 * u, oy - y * u)
        self.drag(start, end)

    # ---- 1 つの状態をまるごと確かめる ----
    def check_state(self, p: Fraction):
        p = float(p)
        st = self.drawn()
        (px, py), (fx, fy), (hx, hy) = st["P"], st["F"], st["H"]
        # 1 px は 1/32 単位ほど。描いた座標は丸めていないので 1e-6 単位で比べる
        e = 1e-6
        # P は y² = 4px の上
        self.assertClose([px], [py * py / (4 * p)], e, "P が y² = 4px の上にない")
        # 焦点は (p, 0)
        self.assertClose([fx, fy], [p, 0], e, "焦点の位置")
        # H は P から準線 x = −p に下ろした垂線の足
        self.assertClose([hx, hy], [-p, py], e, "垂線の足 H")
        # 準線は x = −p の縦の直線
        dx1, dy1 = self.to_math(st["fr"], st["dir"]["x1"], st["dir"]["y1"])
        dx2, dy2 = self.to_math(st["fr"], st["dir"]["x2"], st["dir"]["y2"])
        self.assertClose([dx1, dx2], [-p, -p], e, "準線の位置")
        self.assertGreater(abs(dy2 - dy1), 5, "準線が短すぎる")
        # 放物線の描いた点：d は小数 2 桁の px（誤差 0.005 px）。x = y²/(4p) の誤差は 0.005/32 + |y|/(2p)·0.005/32 で 0.002 未満
        curve = st["curve"]
        self.assertGreater(len(curve), 50)
        for cx, cy in curve:
            self.assertLess(abs(cx - cy * cy / (4 * p)), 0.002, f"放物線の点 ({cx:.3f}, {cy:.3f}) が y² = 4px の上にない")
        ys = [c[1] for c in curve]
        self.assertLess(min(ys), -1.5)
        self.assertGreater(max(ys), 1.5)
        self.assertLess(abs(min(ys) + max(ys)), 0.01, "放物線が x 軸について対称に描かれていない")
        # 線分 PF・PH の端点（px のまま：線分の端と点の中心）
        fr = st["fr"]
        for seg, a, b, name in ((st["pf"], st["P"], st["F"], "PF"), (st["ph"], st["P"], st["H"], "PH")):
            s1 = self.to_math(fr, seg["x1"], seg["y1"])
            s2 = self.to_math(fr, seg["x2"], seg["y2"])
            self.assertClose(list(s1) + list(s2), list(a) + list(b), e, f"線分 {name} の端")
        # 描いた PH は水平（準線に垂直）
        self.assertLess(abs(st["ph"]["dy"]), 1e-6, "PH が準線に垂直でない")
        # 描いた 2 本の線分の長さが等しい（px のまま。縮尺によらない）
        lpf = math.hypot(st["pf"]["dx"], st["pf"]["dy"])
        lph = math.hypot(st["ph"]["dx"], st["ph"]["dy"])
        self.assertLess(abs(lpf - lph), 1e-6 * max(1, lpf), "描いた PF と PH の長さが違う")
        # 読み取りの欄：p・PF・PH（小数 2 桁：丸めの幅 0.005 に、計算の誤差を少し足して 0.0051）
        rp, rf, rh = self.readout()
        want_pf = math.hypot(px - p, py)
        want_ph = px + p
        self.assertClose([rp], [p], 0.0051, "p の表示")
        self.assertClose([rf], [want_pf], 0.0051, "PF の表示")
        self.assertClose([rh], [want_ph], 0.0051, "PH の表示")
        self.assertEqual(rf, rh, "PF と PH の表示が違う")
        # 焦点・準線のラベル（num は小数 2 桁で、末尾の 0 を出さない）
        labs = self.svg_text("#labs")
        ptxt = format(round(p, 2), "g")
        self.assertIn(f"F({ptxt}, 0)", labs)
        self.assertTrue(any(t.replace(" ", "") == f"準線x=-{ptxt}" for t in labs), f"準線のラベル: {labs}")
        return st

    # ---- テスト ----
    def test_textbook_values(self):
        # PF = PH から y² = 4px（テストが使う式そのものを確かめる）
        x, y, p = __import__("sympy").symbols("x y p", positive=True)
        import sympy as sp
        self.assertEqual(sp.expand((x - p) ** 2 + y ** 2 - (x + p) ** 2), sp.expand(y ** 2 - 4 * p * x))

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("焦点と準線から等距離", body)
        self.assertIn("見るポイント：曲線上のどこでも、PF と PH の長さは等しい", body)
        self.assertIn("y² = 4px", body)
        labs = self.svg_text("#labs")
        for name in ("P", "H", "PF", "PH"):
            self.assertIn(name, labs)
        sl = self.page.locator("#sl")
        self.assertEqual([float(sl.get_attribute(a)) for a in ("min", "max", "value")], [0.5, 2.0, float(P_INIT)])

    def test_initial_state(self):
        self.check_state(P_INIT)

    def test_tick_labels_match_ticks(self):
        # 出ている目盛りの数字が、その目盛りの位置にある（x 軸の下・y 軸の左）
        ox, oy, u = self.frame()
        ts = self.attrs("#labs text", ["x", "y", "text-anchor"])
        txts = [norm(t) for t in self.page.locator("#labs text").all_text_contents()]
        seen = 0
        for t, s in zip(ts, txts):
            if not re.fullmatch(r"-?\d+", s):
                continue
            k = int(s)
            if t["text-anchor"] == "middle" and abs(t["y"] - oy) < 30:  # x 軸の数字
                self.assertLess(abs((t["x"] - ox) / u - k), 1e-6, f"x 軸の数字 {k} の位置")
                seen += 1
            elif t["text-anchor"] == "end" and abs(t["x"] - ox) < 15:  # y 軸の数字
                self.assertLess(abs((oy - t["y"]) / u - k), 0.2, f"y 軸の数字 {k} の位置")
                seen += 1
        self.assertGreater(seen, 3)

    def test_slider_values(self):
        for p in P_VALUES:
            self.set_range("#sl", float(p))
            with self.subTest(p=float(p)):
                self.check_state(p)

    def test_drag_p_along_the_curve(self):
        for p in (Fraction(1), Fraction(1, 2), Fraction(2)):
            self.set_range("#sl", float(p))
            for y in Y_TARGETS:
                self.move_p_to(y)
                with self.subTest(p=float(p), y=y):
                    st = self.check_state(p)
                    py = st["P"][1]
                    # 曲線の範囲の中なら、押した高さに P が来る（外なら端で止まる：|y| ≤ 5、x ≤ 7）
                    ymax = min(5, math.sqrt(28 * float(p)))
                    want = max(-ymax, min(ymax, y))
                    self.assertLess(abs(py - want), 0.1, f"P の高さ {py} / 押した高さ {want}")

    def test_vertex(self):
        # P を頂点（原点）に：PF = PH = p
        self.set_range("#sl", 1.5)
        self.move_p_to(0)
        st = self.check_state(Fraction(3, 2))
        self.assertLess(abs(st["P"][1]), 0.1)
        rp, rf, rh = self.readout()
        self.assertClose([rf, rh], [1.5 + st["P"][1] ** 2 / 6] * 2, 0.0051, "頂点での PF・PH")


if __name__ == "__main__":
    unittest.main()
