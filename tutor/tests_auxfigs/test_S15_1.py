"""S15-1「ad−bc が 0 になる瞬間」：本文の例 A = (1 2; 3 4)（|A| = 1×4 − 2×3 = −2）で、第1列 (1, 3) を固定し、
第2列 (b, d) の先端をドラッグしたときの |A| の表示・平行四辺形・メッセージ。
計画（catalog）は A = (2 3; 4 5) だが、図は本文の例 (1 2; 3 4) を使うと明記している。教科書の数が正しいので、こちらで検査する。
期待する値は、本文の例の数 a = 1, c = 3 とドラッグした (b, d) から Python で計算する。

検査していないこと：
- 塗りの色そのもの（灰色・斜線）。決まりにより色は検査しない。代わりに、符号が同じ状態どうしは同じ塗り、
  符号が違う状態では違う塗りになること、|A| = 0 では塗らないこと（塗り属性が "none"）だけを確かめる。
- 原点のラベル O の置き場所（線を避ける向きの選び方はレイアウト）。
- 「はじめに戻す」のアニメーションの途中（途中の値は 0.5 刻みでない一時的な値。終わったあとの状態を確かめる）。
- ドラッグの 0.5 刻みへの吸着・範囲の端での止まり方そのもの（操作のしかたで、数学ではない）。端の状態の値は確かめる。
"""
from __future__ import annotations

import math
import unittest
from fractions import Fraction as F

import sympy as sp

from harness import FigureCase, norm, nums

A_COL1 = (1, 3)  # 本文の例の第1列 (a, c)
B0 = (2, 4)      # 本文の例の第2列 (b, d)

MUTATIONS = [
    ("固定の第1列の成分を変える", "var A=1, C=3;", "var A=1, C=2;"),
    ("|A| の式の符号を変える", "var det=A*d-b*C;", "var det=A*d+b*C;"),
    ("画面の行列の成分 c の表示を変える", '<span class="c1" id="nc">3</span>', '<span class="c1" id="nc">4</span>'),
    ("|A| の計算の式の表示で b と d を入れ替える", '+par(d)+" − "+par(b)+', '+par(b)+" − "+par(d)+'),
    ("面積の表示を半分にする", '"面積 = " + fmt(Math.abs(det))', '"面積 = " + fmt(Math.abs(det)/2)'),
    ("平行四辺形の頂点の座標を変える", "[[0,0],[A,C],[A+b,C+d],[b,d]]", "[[0,0],[A,C],[A+b,C+d+1],[b,d]]"),
    ("符号のメッセージを入れ替える", "(det>0 ? ", "(det<0 ? "),
    ("|A| = 0 のメッセージを逆にする", "|A| = 0 のとき 逆行列は存在しない", "|A| = 0 のとき 逆行列が存在する"),
    ("第2列の矢印の先を b と d 入れ替えて描く", 'set(E.v2,"x2",X(b)); set(E.v2,"y2",Y(d));', 'set(E.v2,"x2",X(d)); set(E.v2,"y2",Y(b));'),
    ("x 軸の目盛り 1 を 2 の位置に書く", 'T(X(1),Y(YMIN)+16,"1","middle")', 'T(X(2),Y(YMIN)+16,"1","middle")'),
    ("最初の第2列を本文の例から変える", "var B0=2, D0=4;", "var B0=2, D0=5;"),
    ("符号で塗りを変えない", "else if(det>0){", "else if(det>-1e9){"),
]


def det2(a, b, c, d):
    return a * d - b * c


def show(v) -> str:
    """図の数の書き方（整数は小数点なし、0.5 刻みは 1 桁）。テスト側で期待する文字列を作るのに使う。"""
    v = F(v)
    return str(int(v)) if v.denominator == 1 else str(float(v))


def par(v) -> str:
    return f"({show(v)})" if v < 0 else show(v)


def shoelace(pts):
    """数学の向き（上が正）での符号つき面積。"""
    s = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        s += x1 * y2 - x2 * y1
    return s / 2


class S15(FigureCase):
    FID = "S15-1"

    # ---- 読む ----
    def grid(self):
        """方眼の線から、原点（px）と 1 目盛りの長さ（px）を読む（図の定数は使わない）。"""
        ls = self.attrs("#grid line", ["x1", "y1", "x2", "y2", "stroke"])
        vx = sorted({round(l["x1"], 3) for l in ls if l["x1"] == l["x2"]})
        hy = sorted({round(l["y1"], 3) for l in ls if l["y1"] == l["y2"]})
        ux = min(b - a for a, b in zip(vx, vx[1:]))
        uy = min(b - a for a, b in zip(hy, hy[1:]))
        axes = [l for l in ls if l["stroke"] == "#111"]
        ox = [l["x1"] for l in axes if l["x1"] == l["x2"]][0]
        oy = [l["y1"] for l in axes if l["y1"] == l["y2"]][0]
        return (ox, oy), ux, uy

    def to_unit(self, x, y):
        (ox, oy), ux, uy = self.grid()
        return ((x - ox) / ux, (oy - y) / uy)

    def to_svg(self, u, v):
        (ox, oy), ux, uy = self.grid()
        return (ox + u * ux, oy - v * uy)

    def state(self):
        """画面の行列の成分・式・|A|・メッセージと、描いた矢印・平行四辺形（座標は方眼の単位）。"""
        s = {
            "a": nums(self.text("#na"))[0], "b": nums(self.text("#nb"))[0],
            "c": nums(self.text("#nc"))[0], "d": nums(self.text("#nd"))[0],
            "expr": self.text("#nexpr"), "det": nums(self.text("#ndet"))[0], "msg": self.text("#msg"),
        }
        for k in ("v1", "v2", "s1", "s2"):
            l = self.attrs(f"#{k}", ["x1", "y1", "x2", "y2"])[0]
            s[k] = (self.to_unit(l["x1"], l["y1"]), self.to_unit(l["x2"], l["y2"]))
        kn = self.attrs("#knob", ["cx", "cy"])[0]
        s["knob"] = self.to_unit(kn["cx"], kn["cy"])
        p = self.attrs("#para", ["points", "fill"])[0]
        s["para"] = [self.to_unit(*map(float, q.split(","))) for q in str(p["points"]).split()]
        s["fill"] = p["fill"]
        return s

    # ---- 動かす ----
    def drag_to(self, b, d):
        """第2列の先端（●）を、方眼の点 (b, d) までドラッグする。"""
        self.page.locator("#fig").scroll_into_view_if_needed()
        kn = self.attrs("#knob", ["cx", "cy"])[0]
        start = self.svg_to_page("#fig", kn["cx"], kn["cy"])
        end = self.svg_to_page("#fig", *self.to_svg(b, d))
        self.drag(start, end)

    # ---- 1 つの状態をまるごと確かめる ----
    def check_state(self, b, d, s=None):
        s = s or self.state()
        a, c = A_COL1
        want = det2(F(a), F(b), F(c), F(d))
        # 表示はすべて 0.5 刻みの数を小数 2 桁で出す：丸め誤差は 0.005 以下
        self.assertClose([s["a"], s["b"], s["c"], s["d"]], [a, b, c, d], 0.005, "行列の成分")
        self.assertEqual(s["expr"], f"{show(a)}×{par(d)} - {par(b)}×{show(c)}", "|A| = ad − bc の式")
        self.assertClose(s["det"], float(want), 0.005, "|A| の値")
        # 描いた座標は計算どおりの値（px の割り算の誤差だけ）：0.01 目盛り
        tol = 0.01
        self.assertClose(s["v1"][0] + s["v1"][1], [0, 0, a, c], tol, "第1列の矢印")
        self.assertClose(s["v2"][0] + s["v2"][1], [0, 0, b, d], tol, "第2列の矢印")
        self.assertClose(s["knob"], [b, d], tol, "ドラッグの●")
        self.assertClose(s["s1"][0] + s["s1"][1], [a, c, a + b, c + d], tol, "第1列の先から引いた辺")
        self.assertClose(s["s2"][0] + s["s2"][1], [b, d, a + b, c + d], tol, "第2列の先から引いた辺")
        self.assertEqual(len(s["para"]), 4)
        self.assertClose([x for p in s["para"] for x in p], [0, 0, a, c, a + b, c + d, b, d], tol, "平行四辺形の頂点")
        # 平行四辺形の符号つき面積 = ad − bc（第1列→第2列の順で回る）
        area = shoelace(s["para"])
        self.assertClose(area, float(want), 0.05, "描いた平行四辺形の面積")
        # 描いた 2 本の矢印の外積の符号が |A| の符号
        (_, p1), (_, p2) = s["v1"], s["v2"]
        cr = p1[0] * p2[1] - p1[1] * p2[0]
        if want != 0:
            self.assertEqual(cr > 0, want > 0, "描いた向きと |A| の符号")
        msg = norm(s["msg"])
        if want == 0:
            self.assertIn("面積 = 0", msg)
            self.assertIn("|A| = 0 のとき 逆行列は存在しない", msg)
            self.assertLess(abs(cr), 0.02, "|A| = 0 なのに 2 本が平行に描かれていない")
            self.assertEqual(s["fill"], "none", "|A| = 0 なのに塗っている")
        else:
            self.assertNotIn("存在しない", msg)
            self.assertClose(nums(msg.split("面積 =")[1])[:1], [abs(float(want))], 0.005, "面積の表示")
            self.assertIn(f"（|A| = {show(want)} の絶対値）", msg)
            if want > 0:
                self.assertIn("|A| > 0", msg)
                self.assertIn("左回り", msg)
                self.assertNotIn("右回り", msg)
            else:
                self.assertIn("|A| < 0", msg)
                self.assertIn("右回り", msg)
                self.assertNotIn("左回り", msg)
            self.assertNotEqual(s["fill"], "none")
        return s

    # ---- テスト ----
    def test_textbook_values(self):
        # 本文の例 |1 2; 3 4| = −2 と、使う平行な点が本当に |A| = 0 になること
        self.assertEqual(sp.Matrix([[1, 2], [3, 4]]).det(), -2)
        self.assertEqual(det2(1, *B0[:1], 3, B0[1]), -2)
        for b, d in ((1, 3), (F(1, 2), F(3, 2)), (F(3, 2), F(9, 2))):
            self.assertEqual(sp.Matrix([[1, b], [3, d]]).det(), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("ad-bc が 0 になる瞬間", body)
        self.assertIn("見るポイント：2本の列ベクトルが重なると |A|=0：面積がつぶれる", body)
        self.assertIn("A = 1 2 3 4", body)  # 行列は 1 行目 (a b)、2 行目 (c d) の順
        self.assertIn("第1列（固定）", body)
        self.assertIn("第2列（●をドラッグ）", body)
        self.assertIn("|A| は行列式の記号（絶対値ではないので負にもなる）", body)
        # 第1列 (a, c) と第2列 (b, d) の色分け：第1列の色の数字は a と c
        c1 = [norm(t) for t in self.page.locator(".nums .c1").all_text_contents()]
        c2 = [norm(t) for t in self.page.locator(".nums .c2").all_text_contents()]
        self.assertEqual(c1, ["1", "3"])
        self.assertEqual(c2, ["2", "4"])

    def test_grid_and_tick_labels(self):
        (ox, oy), ux, uy = self.grid()
        self.assertAlmostEqual(ux, uy, delta=0.01, msg="方眼が正方形でない（面積・平行が正しく見えない）")
        ts = self.attrs("#grid text", ["x", "y"])
        labels = [norm(t) for t in self.page.locator("#grid text").all_text_contents()]
        ones = [(t["x"], t["y"]) for t, s in zip(ts, labels) if s == "1"]
        self.assertEqual(len(ones), 2)
        # 目盛り 1 の位置（半目盛り以内）：x 軸の 1 は x = 1 の線の下、y 軸の 1 は y = 1 の線の横
        xs = [p for p in ones if abs(self.to_unit(*p)[0] - 1) < 0.5]
        ys = [p for p in ones if abs(self.to_unit(*p)[1] - 1) < 0.5]
        self.assertEqual(len(xs), 1, "x 軸の目盛り 1 が x = 1 に無い")
        self.assertEqual(len(ys), 1, "y 軸の目盛り 1 が y = 1 に無い")
        self.assertIn("x", labels)
        self.assertIn("y", labels)

    def test_initial_state_is_textbook_example(self):
        s = self.check_state(*B0)
        self.assertClose(s["det"], -2, 0.005)

    def test_drag_many_points(self):
        pts = [(4, 1), (-1, 2), (3, 0), (0, 4), (F(5, 2), F(1, 2)), (-1, -1), (5, 5), (-1, 5), (5, -1),
               (F(1, 2), 5), (2, F(7, 2)), (4, 3), (0, -1), (-F(1, 2), F(3, 2))]
        for b, d in pts:
            self.drag_to(b, d)
            with self.subTest(b=b, d=d):
                self.check_state(b, d)

    def test_parallel_columns_collapse(self):
        # 第1列 (1, 3) と平行な点：|A| = 0、平行四辺形がつぶれる
        for b, d in ((1, 3), (F(1, 2), F(3, 2)), (F(3, 2), F(9, 2))):
            self.drag_to(b, d)
            with self.subTest(b=b, d=d):
                s = self.check_state(b, d)
                self.assertClose(s["det"], 0, 0.005)
                self.assertClose(shoelace(s["para"]), 0, 0.05)
        # 平行のすぐ隣では 0 でない
        self.drag_to(1, F(7, 2))
        s = self.check_state(1, F(7, 2))
        self.assertClose(s["det"], 0.5, 0.005)

    def test_sign_flips_across_the_first_column(self):
        # 第1列の直線をまたぐと、|A| の符号と塗りが入れかわる（同じ符号どうしは同じ塗り）
        fills = {}
        for b, d in ((2, 4), (4, 1), (-1, 2), (0, 4), (1, 3), (5, -1), (-1, -1)):
            self.drag_to(b, d)
            s = self.check_state(b, d)
            want = det2(1, b, 3, d)
            key = (want > 0) - (want < 0)
            fills.setdefault(key, set()).add(s["fill"])
        self.assertEqual(set(fills), {-1, 0, 1})
        for k, v in fills.items():
            self.assertEqual(len(v), 1, f"同じ符号なのに塗りが違う: {k} {v}")
        self.assertNotEqual(fills[1], fills[-1], "符号が違うのに塗りが同じ")

    def test_reset_returns_to_textbook_example(self):
        self.drag_to(1, 3)
        self.check_state(1, 3)
        self.click("#reset", wait_ms=900)
        self.check_state(*B0)


if __name__ == "__main__":
    unittest.main()
