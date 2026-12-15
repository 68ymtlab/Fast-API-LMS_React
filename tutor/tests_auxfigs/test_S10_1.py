"""S10-1「行基本変形と式の対応」：本文の例 x + 2y = 1, 2x + 7y = -1 の拡大係数行列を、本文の順の行基本変形で
(1 2 1 / 2 7 -1) → (1 2 1 / 0 3 -3) → (1 2 1 / 0 1 -1) → (1 0 3 / 0 1 -1) と進め、各段階の行列・式・2 直線・解の印を見せる。
期待する値は、最初の拡大係数行列と本文の 3 つの変形から Python（fractions・sympy）で計算する。

検査していないこと：
- 「次の変形」「戻す」を押した直後のアニメーションの途中の直線（途中は 2 つの段階の間の補間で、どの段階の式でもない）。
  押してから動きが終わるのを待って（約 0.7 秒）、止まった状態だけを確かめる。
- 行を太字にする強調（文字の太さは検査しない）。変わった行は「← この行」の印で確かめる。
"""
from __future__ import annotations

import re
import unittest
from fractions import Fraction as F

import sympy as sp

from harness import FigureCase, norm

M0 = [[1, 2, 1], [2, 7, -1]]  # 本文の例の拡大係数行列（x + 2y = 1, 2x + 7y = -1）
# 本文の順の変形：(種類, 変える行, 使う行, 倍数)。行は 1 から数える
OPS = [("add", 2, 1, F(-2)), ("scale", 2, None, F(1, 3)), ("add", 1, 2, F(-2))]
OP_LABELS = ["2行+1行×(-2)", "2行×(1/3)", "1行+2行×(-2)"]  # 本文の変形の名前
SOL = (3, -1)  # 本文の解（下の test_textbook_values で確かめる）
XR, YR = (-2, 5), (-3, 3)  # 座標平面の範囲（計画）


def apply(M, op):
    kind, i, j, k = op
    M = [list(r) for r in M]
    if kind == "add":
        M[i - 1] = [a + k * b for a, b in zip(M[i - 1], M[j - 1])]
    else:
        M[i - 1] = [k * a for a in M[i - 1]]
    return M


def stages():
    out = [[[F(v) for v in r] for r in M0]]
    for op in OPS:
        out.append(apply(out[-1], op))
    return out


STAGES = stages()
CHANGED = [None] + [op[1] for op in OPS]  # 各段階で変わった行


def parse_op(label: str):
    """画面の操作名を (種類, 変える行, 使う行, 倍数) に読む。"""
    s = norm(label).replace(" ", "")
    m = re.fullmatch(r"(\d)行\+(\d)行×\((-?\d+)(?:/(\d+))?\)", s)
    if m:
        return ("add", int(m[1]), int(m[2]), F(int(m[3]), int(m[4] or 1)))
    m = re.fullmatch(r"(\d)行×\((-?\d+)(?:/(\d+))?\)", s)
    if m:
        return ("scale", int(m[1]), None, F(int(m[2]), int(m[3] or 1)))
    raise AssertionError(f"操作名が読めない: {label!r}")


def parse_eq(s: str):
    """画面の式（例 'x + 2y = 1', '3y = -3', 'x = 3'）を [x の係数, y の係数, 右辺] に読む。"""
    s = norm(s).replace(" ", "")
    lhs, rhs = s.split("=")
    coef = {"x": F(0), "y": F(0)}
    pos = 0
    for m in re.finditer(r"([+-]?)(\d+(?:\.\d+)?(?:/\d+)?)?([xy])", lhs):
        if m.start() != pos:
            raise AssertionError(f"式が読めない: {s!r}")
        pos = m.end()
        c = F(m[2]) if m[2] else F(1)
        coef[m[3]] += -c if m[1] == "-" else c
    if pos != len(lhs):
        raise AssertionError(f"式が読めない: {s!r}")
    return [coef["x"], coef["y"], F(rhs)]


class S10(FigureCase):
    FID = "S10-1"
    WAIT = 1000  # アニメーション（0.7 秒）が終わるのを待つ

    # ---- 読む ----
    def frame(self):
        """方眼の線から、原点（px）と 1 目盛りの長さ（px）を読む。図の縮尺によらずに数学の座標へ直すため。"""
        g = self.lines("#grid line")
        vx = sorted({round(l["x1"], 3) for l in g if abs(l["x1"] - l["x2"]) < 1e-6})
        hy = sorted({round(l["y1"], 3) for l in g if abs(l["y1"] - l["y2"]) < 1e-6})
        self.assertEqual(len(vx), XR[1] - XR[0] + 1, "縦の方眼の本数")
        self.assertEqual(len(hy), YR[1] - YR[0] + 1, "横の方眼の本数")
        ux, uy = (vx[-1] - vx[0]) / (XR[1] - XR[0]), (hy[-1] - hy[0]) / (YR[1] - YR[0])
        for a, b in zip(vx, vx[1:]):
            self.assertAlmostEqual(b - a, ux, delta=0.01)
        for a, b in zip(hy, hy[1:]):
            self.assertAlmostEqual(b - a, uy, delta=0.01)
        xa = self.lines("#xaxis")[0]
        ya = self.lines("#yaxis")[0]
        ox, oy = ya["x1"], xa["y1"]
        # 軸が方眼の x = 0, y = 0 の線に重なっている
        self.assertAlmostEqual(ox, vx[0] - XR[0] * ux, delta=0.01)
        self.assertAlmostEqual(oy, hy[0] + YR[1] * uy, delta=0.01)
        return ox, oy, ux, uy

    def to_math(self, fr, x, y):
        ox, oy, ux, uy = fr
        return (x - ox) / ux, (oy - y) / uy

    def t(self, selector: str) -> str:
        """SVG の text 要素の文字（inner_text は SVG では使えないので textContent）。"""
        return norm(self.page.locator(selector).first.text_content())

    def matrix(self):
        return [[F(norm(self.t(f"#m{r}{c}")).replace(" ", "")) for c in (1, 2, 3)] for r in (1, 2)]

    def check_stage(self, i):
        """段階 i の画面全部を、計算した行列と比べる。"""
        want = STAGES[i]
        with self.subTest(stage=i):
            # 行列の 6 成分
            self.assertEqual(self.matrix(), want, "拡大係数行列")
            # 右の連立方程式が、その段階の行列の各行
            self.assertEqual(parse_eq(self.t("#eq1")), want[0], "1 行の式")
            self.assertEqual(parse_eq(self.t("#eq2")), want[1], "2 行の式")
            # 操作名
            op = self.t("#opname")
            if i == 0:
                self.assertEqual(op, "変形前")
            else:
                self.assertEqual(op, OP_LABELS[i - 1])
                # 書いてある操作を前の段階に施すと、この段階になる
                self.assertEqual(apply(STAGES[i - 1], parse_op(op)), want, f"操作名 {op} と行列の変化が合わない")
            # 「← この行」の印が、変わった行にだけ付く
            marks = [self.t("#mk1"), self.t("#mk2")]
            for r in (1, 2):
                if CHANGED[i] == r:
                    self.assertIn("この行", marks[r - 1], f"{r} 行が変わったのに印が無い")
                else:
                    self.assertEqual(marks[r - 1], "", f"変わっていない {r} 行に印がある")
            # この段階の連立方程式の解は (3, -1)（どの段階でも同じ）
            x, y = sp.symbols("x y")
            s = sp.solve([want[0][0] * x + want[0][1] * y - want[0][2], want[1][0] * x + want[1][1] * y - want[1][2]], [x, y])
            self.assertEqual((s[x], s[y]), SOL)
            self.assertEqual(self.t("#sollab"), "解 (3, -1)")
            # 描いた 2 直線
            fr = self.frame()
            pts = []
            for sel, row in (("#L1", want[0]), ("#L2", want[1])):
                l = self.lines(sel)[0]
                p = self.to_math(fr, l["x1"], l["y1"])
                q = self.to_math(fr, l["x2"], l["y2"])
                a, b, c = (float(v) for v in row)
                for P in (p, q):
                    # 端点の座標は px の小数のまま：数学の座標で 0.01 以内（1 目盛り 40px 程度なので 0.4px）
                    self.assertLess(abs(a * P[0] + b * P[1] - c), 0.01 * (abs(a) + abs(b)), f"{sel} の端点 {P} が {row} の直線上に無い")
                    # 端点は表示範囲の中、しかも枠の上（範囲いっぱいに引いてある）
                    self.assertTrue(XR[0] - 0.01 <= P[0] <= XR[1] + 0.01 and YR[0] - 0.01 <= P[1] <= YR[1] + 0.01, f"{sel} の端点 {P} が範囲の外")
                    self.assertTrue(min(abs(P[0] - XR[0]), abs(P[0] - XR[1]), abs(P[1] - YR[0]), abs(P[1] - YR[1])) < 0.01,
                                    f"{sel} の端点 {P} が枠の上に無い")
                self.assertGreater(abs(p[0] - q[0]) + abs(p[1] - q[1]), 1, f"{sel} がつぶれている")
                pts.append((p, q))
            # 描いた 2 直線の交点が (3, -1)
            (p1, q1), (p2, q2) = pts
            d1, d2 = (q1[0] - p1[0], q1[1] - p1[1]), (q2[0] - p2[0], q2[1] - p2[1])
            den = d1[0] * d2[1] - d1[1] * d2[0]
            t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
            self.assertLess(abs(p1[0] + t * d1[0] - SOL[0]) + abs(p1[1] + t * d1[1] - SOL[1]), 0.02, "描いた 2 直線の交点")
            # 解の印（円）が (3, -1) の位置
            c = self.attrs("#sol", ["cx", "cy"])[0]
            P = self.to_math(fr, c["cx"], c["cy"])
            self.assertLess(abs(P[0] - SOL[0]) + abs(P[1] - SOL[1]), 0.01, f"解の印の位置 {P}")

    # ---- テスト ----
    def test_textbook_values(self):
        # 本文の各段階の行列（計画の must_be_true にも書いてある）と、元の連立方程式の解
        self.assertEqual(STAGES, [[[1, 2, 1], [2, 7, -1]], [[1, 2, 1], [0, 3, -3]], [[1, 2, 1], [0, 1, -1]], [[1, 0, 3], [0, 1, -1]]])
        A, b = sp.Matrix([r[:2] for r in M0]), sp.Matrix([r[2] for r in M0])
        self.assertEqual(tuple(A.LUsolve(b)), SOL)
        # 操作名の読み方そのものを確かめる
        self.assertEqual([parse_op(s) for s in OP_LABELS], OPS)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("行基本変形と式の対応", body)
        self.assertIn("見るポイント：行を変形しても、下のグラフの交点（解）は動かない", body)
        labels = self.svg_text("#fig")
        self.assertIn("1行の式", labels)
        self.assertIn("2行の式", labels)

    def test_axis_tick_labels(self):
        # 目盛りの数が、方眼の位置に合っている
        fr = self.frame()
        ox, oy, ux, uy = fr
        xs = self.attrs("#ticks text[text-anchor='middle']", ["x"])
        xt = [norm(t) for t in self.page.locator("#ticks text[text-anchor='middle']").all_text_contents()]
        self.assertEqual(sorted(int(t) for t in xt), [k for k in range(XR[0], XR[1] + 1) if k != 0])
        for t, d in zip(xt, xs):
            self.assertAlmostEqual((d["x"] - ox) / ux, int(t), delta=0.02, msg=f"x の目盛り {t}")
        ys = self.attrs("#ticks text[text-anchor='end']", ["y"])
        yt = [norm(t) for t in self.page.locator("#ticks text[text-anchor='end']").all_text_contents()]
        ynum = [(t, d) for t, d in zip(yt, ys) if re.fullmatch(r"-?\d+", t) and t != "0"]  # 軸の名前 x と原点の 0 を除く
        self.assertEqual(sorted(int(t) for t, _ in ynum), [k for k in range(YR[0], YR[1] + 1) if k != 0])
        # y の目盛りの文字は、その高さの方眼の線の近く（文字の基準線のずれ分として 0.3 目盛りまで）
        for t, d in ynum:
            self.assertLess(abs((oy - d["y"]) / uy - int(t)), 0.3, f"y の目盛り {t}")
        # 上下の向き：大きい数ほど上
        order = sorted(ynum, key=lambda td: td[1]["y"])
        self.assertEqual([int(t) for t, _ in order], sorted((int(t) for t, _ in ynum), reverse=True))

    def test_initial_state(self):
        self.check_stage(0)
        self.assertTrue(self.page.locator("#back").is_disabled())
        self.assertFalse(self.page.locator("#next").is_disabled())

    def test_next_walks_through_all_stages(self):
        for i in range(1, len(STAGES)):
            self.click("#next", wait_ms=self.WAIT)
            self.check_stage(i)
        self.assertTrue(self.page.locator("#next").is_disabled(), "最後の段階で「次の変形」が押せる")

    def test_back_returns_to_each_stage(self):
        for _ in range(len(STAGES) - 1):
            self.click("#next", wait_ms=self.WAIT)
        for i in range(len(STAGES) - 2, -1, -1):
            self.click("#back", wait_ms=self.WAIT)
            self.check_stage(i)
        self.assertTrue(self.page.locator("#back").is_disabled())


MUTATIONS = [
    ("2 段階目の行列の成分を変える", "{M:[[1,2,1],[0,3,-3]]", "{M:[[1,2,1],[0,3,-2]]"),
    ("操作名の倍数を変える", "op:'2行×(1/3)'", "op:'2行×(1/2)'"),
    ("式の y の項の符号を入れ替える", "(b>0? ' + ':' - ')", "(b>0? ' - ':' + ')"),
    ("直線の終点を 1 目盛りずらす", "el.setAttribute('x2',px(s[1][0]));", "el.setAttribute('x2',px(s[1][0]+1));"),
    ("解のラベルの x と y を入れ替える", "'解 ('+num(S[0])+', '+num(S[1])+')'", "'解 ('+num(S[1])+', '+num(S[0])+')'"),
    ("解の印の y の符号を変える", "E('sol').setAttribute('cy',py(S[1]));", "E('sol').setAttribute('cy',py(-S[1]));"),
    ("「この行」の印を別の行に付ける", "op:'1行+2行×(-2)', row:0}", "op:'1行+2行×(-2)', row:1}"),
    ("x の目盛りの数をずらす", "t.textContent=x;", "t.textContent=x+1;"),
    ("y 軸の向きを逆にする", "return OY + (YMAX-y)*SC;", "return OY + (y-YMIN)*SC;"),
]


if __name__ == "__main__":
    unittest.main()
