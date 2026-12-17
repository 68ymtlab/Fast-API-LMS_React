"""S32-1「平行に使うか、垂直に使うか」：教科書の例題1.8・1.9 の点 A(2, 2) とベクトル 𝕒 = (2, −1) で、
𝕒 に平行な直線（x + 2y = 6）と垂直な直線（y = 2x − 2）を切り替え、スライダー t で直線上の点 P を動かす。
期待する値は、A と 𝕒 から Python（sympy）で計算する。描いた点・線の座標は、図の方眼（1 マス = 1）と軸の交点（原点）から
数学の座標に読みかえて比べる（縮尺によらない）。

検査していないこと：
- 直線の式のラベル（赤い文字）が赤い直線のそばにあるか：置き場所は線の端の近くで、レイアウトしだいで離れるため。
  ラベルの式そのものは、描いた直線の式と同じかを確かめる。
- 垂直のときの t と P の対応（P = A + t·(何か)）：画面に式が出ていないので、P が直線上にあり t = 0 で A に重なることだけを確かめる。
- 直線の現れ方の動き（ふわっと出る）：数学の内容ではないため。
"""
from __future__ import annotations

import re
import statistics
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([2, 2])    # 例題1.8・1.9 の点 A
a = sp.Matrix([2, -1])   # 例題1.8・1.9 のベクトル 𝕒
X, Y, T = sp.symbols("x y t")

# 平行：(x, y) = A + t𝕒 から t を消す
_par = sp.solve([sp.Eq(X, A[0] + T * a[0]), sp.Eq(Y, A[1] + T * a[1])], [Y, T], dict=True)[0]
LINE_PARA = sp.expand(Y - _par[Y])          # y + x/2 − 3 = 0（すなわち x + 2y = 6）
# 垂直：(P − A)·𝕒 = 0
LINE_PERP = sp.expand((sp.Matrix([X, Y]) - A).dot(a))  # 2x − y − 2 = 0（すなわち y = 2x − 2）

TOL = 0.01  # 座標は SVG の属性に浮動小数のまま書かれる。px の丸め（0.36 px 程度）まで見込んで 0.01 マス

MUTATIONS = [
    ("𝕒 の成分を変える", "var A=[2,2], a=[2,-1];", "var A=[2,2], a=[2,-2];"),
    ("平行の直線の描き方を変える", "y2=(6-x2)/2;", "y2=(7-x2)/2;"),
    ("垂直の直線の描き方を変える", "x2=(y2+2)/2;", "x2=(y2+3)/2;"),
    ("垂直の直線のラベルを変える", 'linelab.textContent="y = 2x − 2";', 'linelab.textContent="y = 2x − 3";'),
    ("平行の媒介変数の式の表示を変える", "+ t(2, −1)<br>", "+ t(2, 1)<br>"),
    ("平行のときの P の式を変える", "P=[A[0]+t*a[0], A[1]+t*a[1]];", "P=[A[0]+t*a[0], A[1]-t*a[1]];"),
    ("垂直のときの P を直線から外す", "P=[A[0]+t*d[0], A[1]+t*d[1]];", "P=[A[0]+t*d[0], A[1]+t*d[0]];"),
    ("点 A のラベルを変える", 'labA.textContent="A(2, 2)";', 'labA.textContent="A(2, 3)";'),
    ("x 軸の目盛の数を変える", 'String(v), "middle"', 'String(v+1), "middle"'),
    ("直角記号の 𝕒 の側の向きを変える", "v=[a[0]/na*S, -a[1]/na*S]", "v=[a[0]/na*S, a[1]/na*S]"),
    ("内積の表示を変える", "fmt(dot).replace", "fmt(dot+1).replace"),
    ("見るポイントの 𝕒 を変える", "</span> = (2, −1) でも、", "</span> = (1, −1) でも、"),
    ("ボタンの例題の番号を変える", "垂直（例題1.9）", "垂直（例題1.8）"),
]


def parse_eq(s: str) -> sp.Expr:
    """画面の「x + 2y = 6」のような 1 次式を sympy の式（左辺 − 右辺）に。"""
    s = norm(s).replace(" ", "")
    s = re.sub(r"(\d)([xy])", r"\1*\2", s)
    lhs, rhs = s.split("=")
    return sp.expand(sp.sympify(lhs) - sp.sympify(rhs))


def same_line(e1: sp.Expr, e2: sp.Expr) -> bool:
    """2 つの 1 次式が同じ直線か（定数倍を除いて等しいか）。"""
    v1 = [e1.coeff(X), e1.coeff(Y), e1.subs({X: 0, Y: 0})]
    v2 = [e2.coeff(X), e2.coeff(Y), e2.subs({X: 0, Y: 0})]
    return all(sp.simplify(v1[i] * v2[j] - v1[j] * v2[i]) == 0 for i in range(3) for j in range(3))


def on_line(e: sp.Expr, p) -> float:
    """点 p から直線 e = 0 までの距離（マス）。"""
    cx, cy = float(e.coeff(X)), float(e.coeff(Y))
    return abs(float(e.subs({X: p[0], Y: p[1]}))) / (cx * cx + cy * cy) ** 0.5


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def dot(u, v):
    return u[0] * v[0] + u[1] * v[1]


def sub(p, q):
    return (p[0] - q[0], p[1] - q[1])


class S32(FigureCase):
    FID = "S32-1"

    # ---- 方眼から数学の座標へ ----
    def frame(self):
        """方眼の縦線・横線の間隔（1 マス）と、軸の交点（原点）を読む。"""
        gl = self.lines("#grid line")
        xs = sorted({round(l["x1"], 3) for l in gl if abs(l["x1"] - l["x2"]) < 1e-6})
        ys = sorted({round(l["y1"], 3) for l in gl if abs(l["y1"] - l["y2"]) < 1e-6})
        sx, sy = statistics.median(b - a for a, b in zip(xs, xs[1:])), statistics.median(b - a for a, b in zip(ys, ys[1:]))
        al = self.lines("#axes line")
        ox = [l["x1"] for l in al if abs(l["x1"] - l["x2"]) < 1e-6][0]
        oy = [l["y1"] for l in al if abs(l["y1"] - l["y2"]) < 1e-6][0]
        return ox, oy, sx, sy, xs, ys

    def m(self, px, py):
        ox, oy, sx, sy = self._f[:4]
        return ((px - ox) / sx, (oy - py) / sy)

    def bbox_center(self, selector):
        b = self.page.locator(selector).first.evaluate("e => { const b = e.getBBox(); return [b.x + b.width/2, b.y + b.height/2]; }")
        return self.m(*b)

    def state(self):
        """描いた A・P・𝕒 の矢印・→AP・赤い直線・直角記号を数学の座標で。"""
        self._f = self.frame()
        ca = self.attrs("#ptA", ["cx", "cy"])[0]
        cp = self.attrs("#ptP", ["cx", "cy", "opacity"])[0]
        av = self.lines("#avec")[0]
        ap = self.lines("#apline")[0]
        ln = self.lines("#theline")[0]
        pls = self.attrs("#rightangle polyline", ["points"])
        ra = [[self.m(*map(float, q.split(","))) for q in str(p["points"]).split()] for p in pls]
        return dict(
            A=self.m(ca["cx"], ca["cy"]), P=self.m(cp["cx"], cp["cy"]), P_op=cp["opacity"],
            a0=self.m(av["x1"], av["y1"]), a1=self.m(av["x2"], av["y2"]),
            ap0=self.m(ap["x1"], ap["y1"]), ap1=self.m(ap["x2"], ap["y2"]), ap_op=ap["opacity"],
            L0=self.m(ln["x1"], ln["y1"]), L1=self.m(ln["x2"], ln["y2"]),
            ra=ra, eq=self.text("#eq"), tlab=self.text("#tlab"), linelab=norm(self.page.locator("#linelab").inner_html()),
        )

    def check_common(self, s, line):
        """どちらの場合にも成り立つこと：A の位置、𝕒 の矢印、赤い直線の式と A を通ること。"""
        self.assertClose(s["A"], [2, 2], TOL, "点 A の位置")
        self.assertClose(s["a0"], [float(A[0]), float(A[1])], TOL, "𝕒 の矢印の始点（A）")
        self.assertClose(sub(s["a1"], s["a0"]), [float(a[0]), float(a[1])], TOL, "𝕒 の矢印の成分")
        # 赤い直線：両端が正しい式の上にあり、端が離れている
        self.assertLess(on_line(line, s["L0"]), TOL, "赤い直線の端 1")
        self.assertLess(on_line(line, s["L1"]), TOL, "赤い直線の端 2")
        self.assertGreater(abs(cross(sub(s["L1"], s["L0"]), (1, 0))) + abs(dot(sub(s["L1"], s["L0"]), (1, 0))), 3)
        # 直線は A を通る（描いた線と A の距離）
        d = sub(s["L1"], s["L0"])
        self.assertLess(abs(cross(d, sub(s["A"], s["L0"]))) / (dot(d, d) ** 0.5), TOL, "赤い直線が A を通る")
        # ラベルの式が、描いた直線と同じ直線
        self.assertTrue(same_line(parse_eq(s["linelab"]), line), f"直線のラベル {s['linelab']!r}")

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う 2 本の直線を、教科書の答えの形と照らす
        self.assertTrue(same_line(LINE_PARA, parse_eq("x + 2y = 6")))
        self.assertTrue(same_line(LINE_PERP, parse_eq("y = 2x - 2")))
        self.assertEqual(LINE_PARA.subs({X: 2, Y: 2}), 0)
        self.assertEqual(LINE_PERP.subs({X: 2, Y: 2}), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("平行に使うか、垂直に使うか", body)
        pt = self.text(".point")
        self.assertRegex(pt, r"𝕒 = \(2, -1\)")
        self.assertEqual(nums(pt.split("=")[1]), [float(a[0]), float(a[1])])
        self.assertIn("平行（例題1.8）", self.text("#bPara"))
        self.assertIn("垂直（例題1.9）", self.text("#bPerp"))
        self.assertEqual(norm(self.page.locator("#labA").inner_html()), "A(2, 2)")
        self.assertEqual(norm(self.page.locator("#labP").text_content()), "P")  # SVG の text 要素（inner_text は使えない）
        self.assertEqual(norm(self.page.locator("#alab").inner_html()), "𝕒")
        # スライダーの範囲は −2〜2
        r = self.attrs("#t", ["min", "max"])[0]
        self.assertEqual((r["min"], r["max"]), (-2.0, 2.0))

    def test_grid_axes_and_tick_labels(self):
        ox, oy, sx, sy, xs, ys = self._f = self.frame()
        # 方眼は等間隔の正方形（直交が目で見て直交に見えるため）
        self.assertLess(max(abs((b - a) - sx) for a, b in zip(xs, xs[1:])), 1e-6)
        self.assertLess(max(abs((b - a) - sy) for a, b in zip(ys, ys[1:])), 1e-6)
        self.assertLess(abs(sx - sy), 1e-6)
        # 範囲：−3 ≤ x ≤ 8、−4 ≤ y ≤ 6
        self.assertClose([self.m(xs[0], 0)[0], self.m(xs[-1], 0)[0]], [-3, 8], TOL, "方眼の x の範囲")
        self.assertClose([self.m(0, ys[-1])[1], self.m(0, ys[0])[1]], [-4, 6], TOL, "方眼の y の範囲")
        # 目盛の数：x 軸の数は、その位置の x、y 軸の数は、その位置の y（文字の中心で 0.4 マスまで）
        n = self.page.locator("#axes text").count()
        seen = []
        for i in range(n):
            t = norm(self.page.locator("#axes text").nth(i).inner_html())
            if not re.fullmatch(r"-?\d+", t):
                continue
            cx, cy = self.bbox_center(f"#axes text >> nth={i}")
            v = float(t)
            if abs(cy) < 0.8 and cx > 0.3:  # x 軸の下
                self.assertLess(abs(cx - v), 0.4, f"x 軸の目盛 {t} の位置 {cx:.2f}")
                seen.append(("x", v))
            else:  # y 軸の左
                self.assertLess(abs(cx), 1.0, f"y 軸の目盛 {t} が軸から離れている")
                self.assertLess(abs(cy - v), 0.4, f"y 軸の目盛 {t} の位置 {cy:.2f}")
                seen.append(("y", v))
        self.assertGreaterEqual(len([s for s in seen if s[0] == "x"]), 2)
        self.assertGreaterEqual(len([s for s in seen if s[0] == "y"]), 2)

    def test_parallel_initial_and_equations(self):
        s = self.state()
        self.assertIn("on", self.attrs("#bPara", ["class"])[0]["class"] or "")
        self.assertEqual(s["tlab"], "t = 1.50")
        self.check_common(s, LINE_PARA)
        # 𝕒 は直線と平行
        self.assertLess(abs(cross(sub(s["a1"], s["a0"]), sub(s["L1"], s["L0"]))), TOL * 20, "𝕒 と直線が平行")
        eq = s["eq"]
        self.assertIn("AP = t 𝕒", eq)
        m = re.search(r"\(x, y\) = \(([^)]*)\) \+ t\(([^)]*)\)", eq)
        self.assertIsNotNone(m, f"媒介変数の式が無い: {eq!r}")
        self.assertEqual(nums(m.group(1)), [float(A[0]), float(A[1])])
        self.assertEqual(nums(m.group(2)), [float(a[0]), float(a[1])])
        red = norm(self.page.locator("#eq .red").inner_text())
        self.assertTrue(same_line(parse_eq(red), LINE_PARA), f"赤の式 {red!r}")
        self.assertEqual(self.attrs("#rightangle polyline", ["points"]), [], "平行なのに直角記号がある")

    def test_parallel_point_follows_2_plus_2t_2_minus_t(self):
        for t in (-2, -1.35, -0.5, 0.05, 0.6, 1.0, 1.5, 2):
            self.set_range("#t", t)
            s = self.state()
            with self.subTest(t=t):
                self.assertEqual(s["tlab"], f"t = {t:.2f}".replace("-", "-"))
                want = A + sp.Rational(str(t)) * a
                self.assertClose(s["P"], [float(want[0]), float(want[1])], TOL, "P = A + t𝕒")
                self.assertLess(on_line(LINE_PARA, s["P"]), TOL, "P が x + 2y = 6 の上")
                # →AP の矢印：A から P へ、t𝕒 と同じ
                self.assertClose(s["ap0"], s["A"], TOL, "→AP の始点")
                self.assertClose(s["ap1"], s["P"], TOL, "→AP の終点")
                self.assertClose(sub(s["ap1"], s["ap0"]), [t * float(a[0]), t * float(a[1])], TOL, "→AP = t𝕒")
                self.assertNotEqual(s["P_op"], 0.0, "P が見えない")
                self.check_common(s, LINE_PARA)

    def test_t_zero_puts_p_on_a(self):
        for mode in ("#bPara", "#bPerp"):
            if mode == "#bPerp":
                self.click("#bPerp")
            self.set_range("#t", 0)
            s = self.state()
            with self.subTest(mode=mode):
                self.assertEqual(s["tlab"], "t = 0.00")
                self.assertClose(s["P"], s["A"], TOL, "t = 0 で P = A")
                if mode == "#bPerp":
                    self.assertEqual(num_after_dot(s["eq"]), 0.0)

    def test_perpendicular_line_and_right_angle(self):
        self.click("#bPerp")
        self.assertIn("on", self.attrs("#bPerp", ["class"])[0]["class"] or "")
        self.assertNotIn("on", self.attrs("#bPara", ["class"])[0]["class"] or "")
        for t in (-2, -1.2, -0.35, 0.05, 0.75, 1.5, 2):
            self.set_range("#t", t)
            s = self.state()
            with self.subTest(t=t):
                self.check_common(s, LINE_PERP)
                self.assertEqual(s["tlab"], f"t = {t:.2f}")
                # 𝕒 は直線と垂直
                d, va = sub(s["L1"], s["L0"]), sub(s["a1"], s["a0"])
                self.assertLess(abs(dot(d, va)) / (dot(d, d) ** 0.5 * dot(va, va) ** 0.5), 1e-3, "𝕒 と直線が垂直")
                # P は y = 2x − 2 の上、P ≠ A、→AP は A から P
                self.assertLess(on_line(LINE_PERP, s["P"]), TOL, "P が y = 2x − 2 の上")
                AP = sub(s["P"], s["A"])
                self.assertGreater(dot(AP, AP) ** 0.5, 0.1, "t ≠ 0 なのに P が A に重なる")
                self.assertClose(s["ap0"], s["A"], TOL, "→AP の始点")
                self.assertClose(s["ap1"], s["P"], TOL, "→AP の終点")
                # →AP·𝕒 = 0（描いたもの）と、画面の値 0
                self.assertLess(abs(dot(AP, (float(a[0]), float(a[1])))), TOL * 5, "描いた →AP·𝕒")
                self.assertIn("AP · 𝕒 =", s["eq"])
                self.assertEqual(num_after_dot(s["eq"]), 0.0, f"→AP·𝕒 の表示 {s['eq']!r}")
                red = norm(self.page.locator("#eq .red").inner_text())
                self.assertTrue(same_line(parse_eq(red), LINE_PERP), f"赤の式 {red!r}")
                # 直角記号：A の角で、1 辺は →AP の向き、もう 1 辺は 𝕒 の向き、正方形
                self.assertEqual(len(s["ra"]), 1, "直角記号が 1 つ無い")
                p1, p2, p3 = s["ra"][0]
                u, v = sub(p1, s["A"]), sub(p3, s["A"])
                lu, lv = dot(u, u) ** 0.5, dot(v, v) ** 0.5
                self.assertLess(abs(cross(u, AP)) / (lu * dot(AP, AP) ** 0.5), 1e-3, "直角記号の辺が →AP の向き")
                self.assertGreater(dot(u, AP), 0)
                self.assertLess(abs(cross(v, va)) / (lv * dot(va, va) ** 0.5), 1e-3, "直角記号の辺が 𝕒 の向き")
                self.assertGreater(dot(v, va), 0)
                self.assertClose(p2, [p1[0] + v[0], p1[1] + v[1]], TOL, "直角記号の角")
                self.assertLess(abs(lu - lv), TOL, "直角記号が正方形")

    def test_labels_sit_by_their_objects(self):
        # 点のラベル・𝕒 のラベルが、その点・矢印から 1.5 マス以内（取り違えて別の所に出ていないか）
        for mode in ("#bPara", "#bPerp"):
            if mode == "#bPerp":
                self.click("#bPerp")
            for t in (-1.5, 1.5):
                self.set_range("#t", t)
                s = self.state()
                with self.subTest(mode=mode, t=t):
                    for sel, p in (("#labA", s["A"]), ("#labP", s["P"]),
                                   ("#alab", ((s["a0"][0] + s["a1"][0]) / 2, (s["a0"][1] + s["a1"][1]) / 2))):
                        c = self.bbox_center(sel)
                        self.assertLess(dot(sub(c, p), sub(c, p)) ** 0.5, 1.5, f"{sel} が離れている")

    def test_switch_back_to_parallel(self):
        self.set_range("#t", -1)
        self.click("#bPerp")
        self.click("#bPara")
        s = self.state()
        self.check_common(s, LINE_PARA)
        self.assertClose(s["P"], [0, 3], TOL, "t = −1 の P = (0, 3)")
        self.assertEqual(self.attrs("#rightangle polyline", ["points"]), [])


def num_after_dot(eq: str) -> float:
    """「AP · 𝕒 = 0」の = の右の数。"""
    m = re.search(r"AP · 𝕒 = (\S+)", eq)
    if not m:
        raise AssertionError(f"内積の式が無い: {eq!r}")
    return nums(m.group(1))[0]


if __name__ == "__main__":
    unittest.main()
