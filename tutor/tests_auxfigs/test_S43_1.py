"""S43-1「x − x₀ で右へ動く」：楕円 X²/2 + Y²/3 = 1 を (x₀, y₀) だけ平行移動した楕円と、その式。
教科書の例題B.3 の式 3x² + 2y² + 6x − 8y + 5 = 0（中心 (−1, 2)）が最初の状態。
期待する値は、この多項式と、スライダーの (x₀, y₀) から Python（sympy）で計算する。

検査していること：
- 例題B.3 の多項式を平方完成すると (x + 1)²/2 + (y − 2)²/3 = 1 になること（テストの前提）。
- 画面の式（分数の分子・分母）が (x − x₀)²/2 + (y − y₀)²/3 = 1 と同じ式であること（最初・両端・途中・0）。
- スライダーの横の x₀・y₀ の数、中心のラベル「中心 (x₀, y₀)」。
- 描いた赤い楕円の中心が (x₀, y₀)、半径が x 方向 √2・y 方向 √3（方眼の 1 目盛りを単位に、縮尺によらず比べる）。
  中心の十字の印も (x₀, y₀)。灰色のもとの楕円は中心が原点で半径 √2・√3。
- 移動の矢印が原点から (x₀, y₀) へ向かうこと、動かしていない (0, 0) では出ないこと。
- (−1, 2) のときだけ「これが …」の多項式が出て、その多項式が教科書の式そのもので、描いた楕円の端の 4 点がその式を満たすこと。
- 題・見るポイント・注記の言葉と、目盛りの数の位置。

検査していないこと：
- 赤い楕円の途中の点（120 点の折れ線ではなく ellipse 要素なので、中心と半径を確かめれば形は決まる）。
- 楕円が方眼の外にはみ出さないかどうか（レイアウトの問題で、数学の誤りではない）。
- ラベルの置き場所・色（決まりにより検査しない）。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm

x, y = sp.symbols("x y")
TEXTBOOK_POLY = 3 * x**2 + 2 * y**2 + 6 * x - 8 * y + 5  # 例題B.3 の式（= 0）
A2, B2 = 2, 3  # 楕円 X²/A2 + Y²/B2 = 1 の分母（例題B.3 の答えの形）
CENTER = (-1, 2)  # 例題B.3 の中心（下の test_textbook_values で多項式から確かめる）


def target(x0, y0):
    return (x - x0) ** 2 / A2 + (y - y0) ** 2 / B2 - 1


MUTATIONS = [
    ("楕円の半径を入れ替える", "var A=Math.sqrt(2), B=Math.sqrt(3);", "var A=Math.sqrt(3), B=Math.sqrt(2);"),
    ("式の中の符号を逆にする", "(v>0?'−':'+')", "(v>0?'+':'−')"),
    ("y の分母を変える", "frac(term(y0,'y'),'3')", "frac(term(y0,'y'),'2')"),
    ("楕円を動かす向き（上下）を逆にする", "','+(-y0*S)+')'", "','+(y0*S)+')'"),
    ("例題の多項式の符号を変える", "6x − 8y + 5", "6x + 8y + 5"),
    ("例題の多項式を出す状態を変える", "(x0===-1&&y0===2)", "(x0===1&&y0===2)"),
    ("中心のラベルの x と y を入れ替える", "'中心 ('+fmt(x0)+', '+fmt(y0)+')'", "'中心 ('+fmt(y0)+', '+fmt(x0)+')'"),
    ("矢印の先を変える", "arrow.setAttribute('x2',px(x0));", "arrow.setAttribute('x2',px(-x0));"),
    ("スライダーの横の x₀ の表示を変える", "vx.textContent=fmt(x0);", "vx.textContent=fmt(-x0);"),
    ("もとの楕円の中心をずらす", "svg.appendChild(el('ellipse',{cx:px(0)", "svg.appendChild(el('ellipse',{cx:px(1)"),
    ("見るポイントの向きを変える", "上へ2", "下へ2"),
]


def to_sympy(s: str):
    """画面の式（(x + 1)²、3x²、− など）を sympy の式に。"""
    s = norm(s).replace("²", "**2").replace(" ", "")
    s = re.sub(r"(\d)([xy(])", r"\1*\2", s)
    return sp.sympify(s)


# 楕円を動かすと transition（0.25 秒）がかかるので、待つ時間を長くする
class S43(FigureCase):
    FID = "S43-1"
    SETTLE_MS = 450

    STATES = [(-1, 2), (-3, -3), (3, 3), (-3, 3), (3, -3), (0.5, -1.5), (1, 0), (0, 0), (2.5, -0.5), (-1, -2)]

    def set_center(self, x0, y0):
        self.set_range("#sx", x0)
        self.set_range("#sy", y0)

    def frame(self):
        """原点（軸の交点）と 1 目盛りの長さ（方眼の間隔）を、viewBox の単位で。"""
        axes = self.lines("#fig > g[stroke='#111'] line")
        hor = [l for l in axes if abs(l["dy"]) < 1e-6][0]
        ver = [l for l in axes if abs(l["dx"]) < 1e-6][0]
        grid = self.lines("#fig > g[stroke='#cfcfcf'] line")
        xs = sorted(l["x1"] for l in grid if abs(l["dx"]) < 1e-6)
        ys = sorted(l["y1"] for l in grid if abs(l["dy"]) < 1e-6)
        steps = [b - a for a, b in zip(xs, xs[1:])] + [b - a for a, b in zip(ys, ys[1:])]
        unit = steps[0]
        for s in steps:  # 方眼が等間隔（縦と横で同じ縮尺）
            self.assertLess(abs(s - unit), 1e-6, "方眼の間隔が等しくない")
        return ver["x1"], hor["y1"], unit

    def to_math(self, X, Y):
        ox, oy, u = self.frame()
        return (X - ox) / u, (oy - Y) / u

    def shapes(self):
        """楕円と十字の印を、変換（translate）を含めた viewBox の座標で。"""
        return self.page.evaluate("""() => {
            const svg = document.getElementById('fig'); const inv = svg.getScreenCTM().inverse();
            const pt = (e, x, y) => { const q = new DOMPoint(x, y).matrixTransform(inv.multiply(e.getScreenCTM())); return [q.x, q.y]; };
            const ells = [...svg.querySelectorAll('ellipse')].map(e => {
                const cx = +e.getAttribute('cx'), cy = +e.getAttribute('cy'), rx = +e.getAttribute('rx'), ry = +e.getAttribute('ry');
                return {stroke: e.getAttribute('stroke'), c: pt(e, cx, cy), r: pt(e, cx + rx, cy), t: pt(e, cx, cy - ry)};
            });
            const cross = [...svg.querySelectorAll('g.mv line')].map(e => {
                const a = pt(e, +e.getAttribute('x1'), +e.getAttribute('y1')), b = pt(e, +e.getAttribute('x2'), +e.getAttribute('y2'));
                return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
            });
            return {ells, cross};
        }""")

    def check_ellipse(self, e, cx, cy, msg):
        """描いた楕円 e の中心が (cx, cy)、半径が √A2・√B2（数学の座標）。"""
        ox, oy, u = self.frame()
        c = ((e["c"][0] - ox) / u, (oy - e["c"][1]) / u)
        # 座標は x₀ ずらしたぶんの平行移動だけなので、浮動小数の誤差だけを見込む
        self.assertClose(c, [cx, cy], 1e-3, f"{msg} の中心")
        rx = math.hypot(e["r"][0] - e["c"][0], e["r"][1] - e["c"][1]) / u
        ry = math.hypot(e["t"][0] - e["c"][0], e["t"][1] - e["c"][1]) / u
        self.assertClose([rx, ry], [math.sqrt(A2), math.sqrt(B2)], 1e-3, f"{msg} の半径")
        # 右の端は右に、上の端は上にある（縦横が入れ替わっていない）
        self.assertGreater(e["r"][0], e["c"][0])
        self.assertLess(e["t"][1], e["c"][1])

    def red(self):
        return [e for e in self.shapes()["ells"] if e["stroke"] == "#d32f2f"][0]

    def screen_equation(self):
        """画面の式：(分子1/分母1) + (分子2/分母2) − 右辺。"""
        fr = self.page.locator("#eq .fr")
        self.assertEqual(fr.count(), 2)
        parts = [(norm(fr.nth(i).locator(".num").inner_text()), norm(fr.nth(i).locator(".den").inner_text())) for i in range(2)]
        whole = self.text("#eq").replace("\n", " ")
        rhs = re.search(r"=\s*(-?\d+)\s*$", whole)
        self.assertIsNotNone(rhs, f"右辺が読めない: {whole!r}")
        expr = sum(to_sympy(n) / to_sympy(d) for n, d in parts) - int(rhs.group(1))
        return expr, parts

    # ---- テスト ----
    def test_textbook_values(self):
        # 例題B.3 の多項式 = 6 × ((x+1)²/2 + (y−2)²/3 − 1)：中心 (−1, 2)、分母 2 と 3
        self.assertEqual(sp.expand(TEXTBOOK_POLY - 6 * target(*CENTER)), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("x − x₀ で右へ動く".replace("−", "-"), body)
        self.assertIn("(x + 1)² は左へ1、(y - 2)² は上へ2 動いた", body)
        self.assertIn("右に x₀ 動かすと式は x - x₀", body)
        # 見るポイントの向きと、例の中心 (−1, 2) が合う：x + 1 = x − (−1) で左へ 1、y − 2 で上へ 2
        self.assertEqual(sp.expand((x + 1) - (x - CENTER[0])), 0)
        self.assertEqual(sp.expand((y - 2) - (y - CENTER[1])), 0)

    def test_equation_and_numbers_follow_the_sliders(self):
        for x0, y0 in self.STATES:
            self.set_center(x0, y0)
            with self.subTest(x0=x0, y0=y0):
                expr, parts = self.screen_equation()
                # 画面の式が (x − x₀)²/2 + (y − y₀)²/3 − 1 そのもの（x₀, y₀ は 0.5 刻みなので丸めなし）
                self.assertEqual(sp.simplify(expr - target(sp.nsimplify(x0), sp.nsimplify(y0))), 0, f"式 {parts}")
                self.assertTrue(parts[0][0].startswith("(x") or parts[0][0] == "x²")
                self.assertTrue(parts[1][0].startswith("(y") or parts[1][0] == "y²")
                # スライダーの横の数と中心のラベル（0.5 刻みの値を小数 1 桁で出すので、ちょうど一致）
                self.assertClose([float(norm(self.text("#vx"))), float(norm(self.text("#vy")))], [x0, y0], 1e-9, "x₀, y₀ の表示")
                lab = [t for t in self.svg_text("#fig") if t.startswith("中心")]
                self.assertEqual(len(lab), 1, "中心のラベルが無い")
                m = re.fullmatch(r"中心 \((-?[\d.]+), (-?[\d.]+)\)", lab[0])
                self.assertIsNotNone(m, lab[0])
                self.assertClose([float(m.group(1)), float(m.group(2))], [x0, y0], 1e-9, "中心のラベル")

    def test_drawn_ellipses_and_arrow(self):
        for x0, y0 in self.STATES:
            self.set_center(x0, y0)
            with self.subTest(x0=x0, y0=y0):
                sh = self.shapes()
                red = [e for e in sh["ells"] if e["stroke"] == "#d32f2f"]
                grey = [e for e in sh["ells"] if e["stroke"] == "#888"]
                self.assertEqual((len(red), len(grey)), (1, 1))
                self.check_ellipse(red[0], x0, y0, "赤い楕円")
                self.check_ellipse(grey[0], 0, 0, "もとの楕円")
                # 中心の十字の印も (x₀, y₀)
                self.assertEqual(len(sh["cross"]), 2)
                for c in sh["cross"]:
                    self.assertClose(self.to_math(*c), [x0, y0], 1e-3, "中心の印")
                # 矢印：原点 → (x₀, y₀)。動いていないときは出さない
                ar = self.attrs("#fig line[marker-end]", ["x1", "y1", "x2", "y2", "visibility"])
                self.assertEqual(len(ar), 1)
                if x0 == 0 and y0 == 0:
                    self.assertEqual(ar[0]["visibility"], "hidden")
                else:
                    self.assertEqual(ar[0]["visibility"], "visible")
                    self.assertClose(self.to_math(ar[0]["x1"], ar[0]["y1"]), [0, 0], 1e-3, "矢印の始点")
                    self.assertClose(self.to_math(ar[0]["x2"], ar[0]["y2"]), [x0, y0], 1e-3, "矢印の先")

    def test_textbook_example_only_at_its_center(self):
        # 最初の状態が例題B.3（中心 (−1, 2)）
        self.assertClose([float(norm(self.text("#vx"))), float(norm(self.text("#vy")))], CENTER, 1e-9, "最初の x₀, y₀")
        msg = self.text("#ex")
        m = re.fullmatch(r"これが (.+) = 0", msg)
        self.assertIsNotNone(m, f"例の式が無い: {msg!r}")
        self.assertEqual(sp.expand(to_sympy(m.group(1)) - TEXTBOOK_POLY), 0, "出ている多項式が例題B.3 の式でない")
        # 描いた楕円の端の 4 点（数学の座標）が例題B.3 の式を満たす：中心と半径から求めた点を、多項式に代入して 0
        red = self.red()
        ox, oy, u = self.frame()
        c = ((red["c"][0] - ox) / u, (oy - red["c"][1]) / u)
        rx = (red["r"][0] - red["c"][0]) / u
        ry = (red["c"][1] - red["t"][1]) / u
        for px_, py_ in [(c[0] + rx, c[1]), (c[0] - rx, c[1]), (c[0], c[1] + ry), (c[0], c[1] - ry)]:
            # 座標の誤差 1e-3 程度なら、多項式の値（係数は 8 以下、|x|,|y| < 4）は 0.1 より小さい
            self.assertLess(abs(float(TEXTBOOK_POLY.subs({x: px_, y: py_}))), 0.1, f"端の点 ({px_:.3f}, {py_:.3f})")
        # ほかの状態では出さない
        for x0, y0 in [(1, 2), (-1, -2), (0, 0), (-1, 1.5)]:
            self.set_center(x0, y0)
            with self.subTest(x0=x0, y0=y0):
                self.assertEqual(self.text("#ex"), "", "例題の中心でないのに例の式が出た")
        self.set_center(*CENTER)
        self.assertNotEqual(self.text("#ex"), "", "例題の中心に戻しても例の式が出ない")

    def test_tick_labels_at_their_values(self):
        ox, oy, u = self.frame()
        for t in self.attrs("#fig text", ["x", "y", "text-anchor"]):
            pass
        labels = self.page.locator("#fig text").evaluate_all(
            "els => els.map(e => [e.textContent, +e.getAttribute('x'), +e.getAttribute('y'), e.getAttribute('text-anchor')])")
        seen = 0
        for s, X, Y, anc in labels:
            if not re.fullmatch(r"[−-]?\d+", s):
                continue
            v = float(s.replace("−", "-"))
            if anc == "middle":  # x 軸の目盛り：x 座標が値の位置
                self.assertLess(abs((X - ox) / u - v), 1e-3, f"x の目盛り {s}")
            else:  # y 軸の目盛り：文字の下端の少し上が値の位置（目盛りの文字の高さの半分ほど、0.3 目盛りまで）
                self.assertLess(abs((oy - Y) / u - v), 0.3, f"y の目盛り {s}")
            seen += 1
        self.assertGreater(seen, 4)


if __name__ == "__main__":
    unittest.main()
