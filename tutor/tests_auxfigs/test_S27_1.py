"""S27-1「固有ベクトルを軸にすると伸縮だけ」：例題4.3 の A = (1 1; 4 1)、P = (1 1; -2 2)、P⁻¹AP = diag(-1, 3)。
点 x を固有ベクトル (1,-2)（λ = -1）と (1,2)（λ = 3）の向きに x = α(1,-2) + β(1,2) と分け、「変換する」で
各成分が -1 倍・3 倍されて Ax になることを見せる図。期待する値は、この A・P から Python（sympy）で計算する。

図について：
- 計画の c₁, c₂ を、図は α, β と書く（本文では c₁, c₂ を「固有ベクトルの任意の定数倍」の意味で使うため）。
- 計画では x の初期位置が (2,2) だが、図は (2,-2)。初期位置は must_be_true に無いので、どちらでも誤りではない。
  テストは画面の x の値を読んで、その x に対して計算する。

検査していないこと：
- 変換のアニメーションの途中（0 < t < 1）の絵：数学の主張は最初（分解）と最後（-α, 3β と Ax）にあり、途中は時間で変わるだけ。
- 枠の外に出た部分が切り取られて見えないこと（clip-path の見た目）：座標は描いた要素の属性で確かめている。
- 薄い方眼・色・太さ・文字の位置：決まりにより検査しない（要素を選ぶのに色を使うだけ）。
"""
from __future__ import annotations

import unittest
from fractions import Fraction as F

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([[1, 1], [4, 1]])          # 例題4.3 の行列
P = sp.Matrix([[1, 1], [-2, 2]])         # 例題4.3 の P（列が固有ベクトル）
D = sp.diag(-1, 3)                       # 例題4.3 の P⁻¹AP
V1, V2 = (1, -2), (1, 2)                 # λ = -1, 3 の固有ベクトル（P の列）
LAM1, LAM2 = -1, 3

BLUE, GREEN, RED, BLACK = "#1047c8", "#1a7f37", "#c01818", "#1a1a1a"  # 要素を選ぶためだけに使う色

MUTATIONS = [
    ("β の式を変える", "be=(2*ux+uy)/4;", "be=(2*ux+uy)/2;"),
    ("変換後の β 側の倍率を 3 から 2 にする", "k2=be*(1+2*t);", "k2=be*(1+t);"),
    ("Ax の第 2 成分の式を変える", "var Ax=[ux+uy, 4*ux+uy];", "var Ax=[ux+uy, 4*ux-uy];"),
    ("画面の A の成分を変える", "<span>4</span><span>1</span>", "<span>4</span><span>2</span>"),
    ("画面の P⁻¹AP の成分を変える", "<span>−1</span><span>0</span><span>0</span><span>3</span>",
     "<span>1</span><span>0</span><span>0</span><span>3</span>"),
    ("画面の P の成分を変える", "<span>−2</span><span>2</span>", "<span>2</span><span>2</span>"),
    ("固有ベクトル（描く向き）を変える", "var v1=[1,-2], v2=[1,2];", "var v1=[1,-1], v2=[1,2];"),
    ("λ = -1 の直線の傾きを変える", "x1:X(-3.5),y1:Y(7),x2:X(3.5),y2:Y(-7)", "x1:X(-3.5),y1:Y(5),x2:X(3.5),y2:Y(-5)"),
    ("直線の λ のラベルを入れ替える", "'λ = −1',BL", "'λ = 3',BL"),
    ("Ax の式の表示の倍率を変える", "3β(1, 2)</span>", "2β(1, 2)</span>"),
    ("変換後の成分のラベルを変える", "(t>=1?'3β':'β')", "(t>=1?'2β':'β')"),
]


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def pts(s: str) -> list[tuple[float, float]]:
    return [tuple(float(c) for c in p.split(",")) for p in s.split()]


def coeffs(x):
    """x = α v1 + β v2 の α, β（P⁻¹x）を分数で。"""
    c = P.inv() * sp.Matrix([sp.Rational(F(v).numerator, F(v).denominator) for v in x])
    return c[0], c[1]


class S27(FigureCase):
    FID = "S27-1"

    # ---- 読む ----
    def readout(self):
        """画面の x・α・β・Ax（数値）と、Ax の行の式の部分。"""
        r1, r2 = self.text("#r1"), self.text("#r2")
        x = nums(r1.split("=")[1].split(")")[0])
        al = nums(r1.split("α =")[1])[0]
        be = nums(r1.split("β =")[1])[0]
        ax = nums(r2.split("=")[1].split(")")[0])
        return x, al, be, ax, r2

    def frame(self):
        """描いた要素（viewBox の単位、上が正の向きにして原点からのベクトル）。
        polys：枠だけの多角形（分解の平行四辺形）を stroke ごとに、heads：矢じりの先（色・薄さごと）、circles：点。"""
        polys, heads = {}, []
        for d in self.attrs("#dyn polygon", ["points", "fill", "stroke", "opacity"]):
            p = pts(d["points"])
            if d["fill"] == "none":
                polys[d["stroke"]] = p
            else:
                heads.append((d["fill"], d["opacity"], p[0]))
        circles = [(d["fill"], d["opacity"], (d["cx"], d["cy"])) for d in self.attrs("#dyn circle", ["cx", "cy", "fill", "opacity"])]
        return polys, heads, circles

    @staticmethod
    def rel(o, p):
        return (p[0] - o[0], -(p[1] - o[1]))

    def origin_and_scale(self):
        """最初の状態の平行四辺形の始点（原点）と、画面の x の値に対する描いた x の長さの比（縮尺）。"""
        x, *_ = self.readout()
        polys, _, _ = self.frame()
        g = polys["#777"]
        o, wx = g[0], self.rel(g[0], g[2])
        k = (wx[0] ** 2 + wx[1] ** 2) ** 0.5 / (x[0] ** 2 + x[1] ** 2) ** 0.5
        return o, k

    def put_x(self, o, k, u, v):
        """x を (u, v) の位置へ（その位置を押す。図はタップでも x を動かす）。"""
        px, py = self.svg_to_page("#fig", o[0] + k * u, o[1] - k * v)
        self.page.mouse.click(px, py)
        self.page.wait_for_timeout(self.SETTLE_MS)

    POINTS = [(2, -2), (3, 1), (-4.5, 2.5), (0.5, -6), (-1, -3), (1.5, 0.5), (1, 2), (-1, 2), (6.5, -6.5), (-6.5, 6.5)]

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う P・P⁻¹AP・固有ベクトルそのものを、例題の A から確かめる
        self.assertEqual(P.inv() * A * P, D)
        self.assertEqual(A * sp.Matrix(V1), LAM1 * sp.Matrix(V1))
        self.assertEqual(A * sp.Matrix(V2), LAM2 * sp.Matrix(V2))

    def test_static_text_and_matrices(self):
        body = self.body_text()
        self.assertIn("固有ベクトルを軸にすると伸縮だけ", body)
        self.assertIn("見るポイント：固有ベクトル方向に分けると、各方向が -1 倍と 3 倍されるだけ", body)
        mats = self.text(".mats")
        self.assertIn("A = 1 1 4 1", mats)
        self.assertIn("P = 1 1 -2 2", mats)
        self.assertIn("P-1AP = -1 0 0 3", mats)
        # 画面の A・P から P⁻¹AP を計算すると、画面の P⁻¹AP になる（画面の 3 つの行列が互いに合っている）
        sa, sp_, sd = (nums(mats.split(k)[1])[:4] for k in ("A =", "P =", "P-1AP ="))
        Ms = lambda v: sp.Matrix(2, 2, [sp.Rational(int(t)) for t in v])
        self.assertEqual(Ms(sa), A)
        self.assertEqual(Ms(sp_), P)
        self.assertEqual(Ms(sp_).inv() * Ms(sa) * Ms(sp_), Ms(sd))
        self.assertEqual(Ms(sd), D)

    def test_eigen_lines_labels_and_basis_arrows(self):
        labels = self.svg_text("#fig")
        # 青の直線 x₂ = -2x₁ に λ = -1、緑の直線 x₂ = 2x₁ に λ = 3（ラベルの並び：直線の式のすぐ後に λ）
        i1, i2 = labels.index("x₂ = -2x₁"), labels.index("x₂ = 2x₁")
        self.assertEqual(labels[i1 + 1], "λ = -1")
        self.assertEqual(labels[i2 + 1], "λ = 3")
        # 直線の式そのものが、その固有値の固有ベクトルの向き（(1,-2) は x₂ = -2x₁ 上、(1,2) は x₂ = 2x₁ 上）
        self.assertEqual(V1[1], -2 * V1[0])
        self.assertEqual(V2[1], 2 * V2[0])
        # 描いた点線の向き：青（λ = -1）は (1,-2) に平行、緑（λ = 3）は (1,2) に平行（縮尺によらない外積で比べる）
        ls = self.lines("#static line")
        blue = [l for l in ls if l["stroke"] == BLUE and l.get("stroke-dasharray")]
        green = [l for l in ls if l["stroke"] == GREEN and l.get("stroke-dasharray")]
        self.assertEqual((len(blue), len(green)), (1, 1))
        for l, v, nm in ((blue[0], V1, "λ = -1 の直線"), (green[0], V2, "λ = 3 の直線")):
            d = (l["dx"], l["dy"])
            self.assertLess(abs(cross(d, v)) / ((d[0] ** 2 + d[1] ** 2) ** 0.5 * (v[0] ** 2 + v[1] ** 2) ** 0.5), 0.005, nm)
        # 2 本の点線は原点を通る：最初の状態の平行四辺形の始点（= 原点）が両方の直線の上
        o, k = self.origin_and_scale()
        for l in (blue[0], green[0]):
            w = (o[0] - l["x1"], -(o[1] - l["y1"]))
            self.assertLess(abs(cross(w, (l["dx"], l["dy"]))) / (l["dx"] ** 2 + l["dy"] ** 2) ** 0.5, 0.5, "直線が原点を通らない")
        # 基底ベクトル（P の列）の細い矢印：先が k(1,-2) と k(1,2)（矢じりの先の点で比べる。px のまま、許容 0.5px）
        tips = sorted(self.rel(o, pts(d["points"])[0]) for d in self.attrs("#static polygon", ["points"]))
        want = sorted([(k * V1[0], k * V1[1]), (k * V2[0], k * V2[1])])
        for t, w in zip(tips, want):
            self.assertClose(t, w, 0.5, "基底ベクトルの矢印")
        self.assertEqual(len(tips), 2)

    def test_axis_ticks_are_at_plus_minus_5(self):
        o, k = self.origin_and_scale()
        # 目盛の短い線（長さ 8）：x 軸に ±5k、y 軸に ±5k の位置
        ticks = [l for l in self.lines("#static line") if l["stroke"] == BLACK and abs((l["dx"] ** 2 + l["dy"] ** 2) ** 0.5 - 8) < 0.5]
        xs = sorted(round((l["x1"] - o[0]) / k, 2) for l in ticks if abs(l["dx"]) < 1e-6)
        ys = sorted(round(-(l["y1"] - o[1]) / k, 2) for l in ticks if abs(l["dy"]) < 1e-6)
        self.assertEqual(xs, [-5, 5])
        self.assertEqual(ys, [-5, 5])
        # x 軸の目盛の数：文字の x 位置が目盛の位置（中央ぞろえ）で、数が位置と同じ（許容 1px）
        tx = self.attrs("#static text", ["x", "y", "text-anchor"])
        vals = [norm(t) for t in self.page.locator("#static text").all_text_contents()]
        mid = [(nums(v)[0], (d["x"] - o[0]) / k) for v, d in zip(vals, tx) if d["text-anchor"] == "middle" and d["y"] > o[1]]
        self.assertEqual(len(mid), 2)
        for val, pos in mid:
            self.assertLess(abs(val - pos), 1 / k, f"x 軸の目盛の数 {val} の位置 {pos}")
        # y 軸の目盛の数：文字の y 位置が目盛の高さの近く（文字の基準線のずれ 5px＋余裕）で、数が位置と同じ
        end = [(nums(v)[0], -(d["y"] - o[1]) / k) for v, d in zip(vals, tx) if d["text-anchor"] == "end"]
        self.assertEqual(len(end), 2)
        for val, pos in end:
            self.assertLess(abs(val - pos), 8 / k, f"y 軸の目盛の数 {val} の位置 {pos}")

    def check_decomposition(self, polys, heads, x, al, be, o, k, stroke, faded=False):
        """平行四辺形（原点・α v1・x・β v2）と、成分の矢印の先。px のまま、許容 0.5px（座標は丸めずに描いている）。"""
        g = polys[stroke]
        self.assertEqual(len(g), 4)
        self.assertClose(g[0], o, 0.5, "平行四辺形の始点（原点）")
        w = [self.rel(o, p) for p in g]
        self.assertClose(w[1], (k * float(al) * V1[0], k * float(al) * V1[1]), 0.5, "α(1,-2) の頂点")
        self.assertClose(w[2], (k * x[0], k * x[1]), 0.5, "x の頂点")
        self.assertClose(w[3], (k * float(be) * V2[0], k * float(be) * V2[1]), 0.5, "β(1,2) の頂点")
        op = 0.45 if faded else None
        tips = {c: self.rel(o, p) for c, opa, p in heads if (opa == op or (faded and opa is not None and abs(opa - 0.45) < 1e-9))}
        # 成分が 0 のとき図は矢印を描かない（長さ 1px 未満）ので、0 でない成分だけ確かめる
        if al != 0:
            self.assertClose(tips[BLUE], w[1], 0.5, "青の矢印（λ = -1 の成分）の先")
        if be != 0:
            self.assertClose(tips[GREEN], w[3], 0.5, "緑の矢印（λ = 3 の成分）の先")
        self.assertClose(tips[BLACK], w[2], 0.5, "x の矢印の先")

    def test_initial_state(self):
        x, al, be, ax, r2 = self.readout()
        self.assertEqual(x, [2, -2])
        a, b = coeffs(x)
        self.assertEqual((al, be), (float(a), float(b)))   # α = 3/2, β = 1/2 はちょうど表示できる
        self.assertEqual(ax, [float(v) for v in A * sp.Matrix(x)])
        self.assertIn("= -α(1, -2) + 3β(1, 2)", r2)
        labels = self.svg_text("#dyn ~ #lab")
        self.assertEqual(sorted(labels), sorted(["α", "β", "x"]))
        self.assertEqual(self.text("#warn"), "")

    def test_decomposition_at_many_points(self):
        o, k = self.origin_and_scale()
        for u, v in self.POINTS:
            self.put_x(o, k, u, v)
            x, al, be, ax, r2 = self.readout()
            with self.subTest(x=(u, v)):
                self.assertEqual(x, [u, v], "押した位置に x が来ていない")
                a, b = coeffs(x)
                # α, β は 1/8 の倍数。表示は小数 2 桁に丸めてある：誤差 0.005 まで（浮動小数の分を足して 0.0051）
                self.assertClose([al, be], [float(a), float(b)], 0.0051, "α, β の表示")
                # x = α(1,-2) + β(1,2)（テスト側の分数で確かめ直す）
                self.assertEqual(a * sp.Matrix(V1) + b * sp.Matrix(V2), sp.Matrix([sp.nsimplify(u), sp.nsimplify(v)]))
                # Ax の表示 = 行列 A を掛けたもの（x は 0.5 刻みなので Ax も 0.5 刻み、ちょうど表示できる）
                want = A * sp.Matrix([sp.nsimplify(u), sp.nsimplify(v)])
                self.assertClose(ax, [float(want[0]), float(want[1])], 1e-9, "Ax の表示")
                # Ax = -α(1,-2) + 3β(1,2)（固有値倍）がテスト側の計算でも成り立つ
                self.assertEqual(want, LAM1 * a * sp.Matrix(V1) + LAM2 * b * sp.Matrix(V2))
                self.assertIn("= -α(1, -2) + 3β(1, 2)", r2)
                polys, heads, _ = self.frame()
                self.check_decomposition(polys, heads, x, a, b, o, k, "#777")
                self.assertEqual(self.text("#warn"), "")

    def test_transform_scales_components_by_minus1_and_3(self):
        o, k = self.origin_and_scale()
        self.click("#btn", wait_ms=1300)
        self.assertEqual(self.text("#btn"), "もとに戻す")
        # 変換後のまま x を動かしても、描き直しは変換後の形（図は変換後でも x を動かせる）
        for u, v in self.POINTS:
            if (u, v) != (2, -2):
                self.put_x(o, k, u, v)
            x, al, be, ax, r2 = self.readout()
            with self.subTest(x=(u, v)):
                self.assertEqual(x, [u, v])
                a, b = coeffs(x)
                want = A * sp.Matrix([sp.nsimplify(u), sp.nsimplify(v)])
                self.assertClose(ax, [float(want[0]), float(want[1])], 1e-9, "Ax の表示")
                self.assertClose([al, be], [float(a), float(b)], 0.0051, "α, β の表示")
                polys, heads, circles = self.frame()
                # もとの分解は薄く残る
                self.check_decomposition(polys, heads, x, a, b, o, k, "#999", faded=True)
                # 変換後の平行四辺形：原点・-α(1,-2)・Ax・3β(1,2)（px のまま、許容 0.5px）
                g = [self.rel(o, p) for p in polys[RED]]
                self.assertClose(polys[RED][0], o, 0.5, "変換後の平行四辺形の始点")
                self.assertClose(g[1], (k * float(LAM1 * a) * V1[0], k * float(LAM1 * a) * V1[1]), 0.5, "-α(1,-2) の頂点")
                self.assertClose(g[2], (k * float(want[0]), k * float(want[1])), 0.5, "Ax の頂点")
                self.assertClose(g[3], (k * float(LAM2 * b) * V2[0], k * float(LAM2 * b) * V2[1]), 0.5, "3β(1,2) の頂点")
                tips = {c: self.rel(o, p) for c, opa, p in heads if opa is None}
                if a != 0:
                    self.assertClose(tips[BLUE], g[1], 0.5, "変換後の青の矢印の先")
                if b != 0:
                    self.assertClose(tips[GREEN], g[3], 0.5, "変換後の緑の矢印の先")
                if want != sp.zeros(2, 1):
                    self.assertClose(tips[RED], g[2], 0.5, "Ax の矢印の先")
                red = [p for c, opa, p in circles if c == RED]
                self.assertEqual(len(red), 1)
                self.assertClose(self.rel(o, red[0]), g[2], 0.5, "Ax の点")
                labels = self.svg_text("#dyn ~ #lab")
                self.assertIn("-α", labels)
                self.assertIn("3β", labels)
                inside = abs(want[0]) <= 7 and abs(want[1]) <= 7   # 座標平面は -7..7
                self.assertEqual("Ax" in labels, inside, "Ax のラベル")
                self.assertEqual(self.text("#warn") != "", not inside, "枠の外の注意")

    def test_back_to_decomposition(self):
        o, k = self.origin_and_scale()
        self.click("#btn", wait_ms=1300)
        self.click("#btn", wait_ms=1300)
        self.assertEqual(self.text("#btn"), "変換する")
        x, al, be, ax, r2 = self.readout()
        a, b = coeffs(x)
        polys, heads, circles = self.frame()
        self.assertNotIn(RED, polys)
        self.check_decomposition(polys, heads, x, a, b, o, k, "#777")
        self.assertEqual(sorted(self.svg_text("#dyn ~ #lab")), sorted(["α", "β", "x"]))


if __name__ == "__main__":
    unittest.main()
