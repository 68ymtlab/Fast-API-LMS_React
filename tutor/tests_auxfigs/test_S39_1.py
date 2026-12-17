"""S39-1「核：0 に移る点の集まり」：本文の【注】の例 f(x) = (1 1 1)x = x1 + x2 + x3（R^3 → R^1）。
左は空間の点 P と板（ker f：x1 + x2 + x3 = 0）、右は数直線（Im f）の上の f(P) の印。
期待する値は、行列 (1 1 1) から Python（sympy）で計算する。

描いたものは、図に描いてある 3 本の軸（原点から (3,0,0)・(0,3,0)・(0,0,3) への線）を使って、
「空間の点 → 画面の点」の対応（平行投影なので一次式）を作り、その対応で比べる（見る向き・縮尺によらない）。

検査していないこと：
- P の丸の塗り（板より上は塗りつぶし、下は白抜き）と、奥の軸の半分の破線：色・線の種類なので検査しない
  （決まりにより色そのものは見ない）。ただし奥の半分の軸が、手前の軸のちょうど反対向きであることは確かめる。
- 板と軸の前後の重なり（どちらが手前に見えるか）：描く順番の問題で、座標からは決まらない。
- 板の上に残る青い点が「板の上」にあること：画面の 2 次元の点は、どれも板の上のある点の像なので、
  座標からは決まらない。代わりに、f(P) = 0 になった瞬間の P の位置に点が置かれ、f(P) ≠ 0 では増えないことを確かめる。
- 文字の位置・P の文字の置き場所の選び方：レイアウトなので検査しない（軸の名前が正しい軸の先にあることは、いちばん近い軸の先で確かめる）。
"""
from __future__ import annotations

import itertools
import re
import unittest

import sympy as sp

from harness import FigureCase, norm

X1, X2, X3 = sp.symbols("x1 x2 x3")
F_ROW = sp.Matrix([[1, 1, 1]])  # 本文の【注】の例の 1×3 行列
F_EXPR = (F_ROW * sp.Matrix([X1, X2, X3]))[0]
BOX = 3  # 計画：各軸 −3〜3
LINE_MAX = 6  # 計画：数直線 −6〜6

MUTATIONS = [
    ("f(P) の式を変える", "function f10(){return X1+X2+X3;}", "function f10(){return X1+X2-X3;}"),
    ("板（六角形）の頂点を 1 つ変える", "var hex=[[3,0,-3],", "var hex=[[3,0,-2],"),
    ("P から板への縦の線の足を変える", "var fz=-(p[0]+p[1]);", "var fz=-(p[0]-p[1]);"),
    ("数直線の印の位置を変える", "var val=t/10, y=yv(val);", "var val=t/10, y=yv(val*2);"),
    ("数直線の目盛りの数を変える", 'yv(v)+5,String(v).replace("-","−")', 'yv(v)+5,String(v+1).replace("-","−")'),
    ("数直線の印の数を変える", "mLab.textContent=fm(t);", "mLab.textContent=fm(-t);"),
    ("核のメッセージの条件を変える", "msg.innerHTML=(t===0)?", "msg.innerHTML=(t<=0)?"),
    ("P の座標の表示で x1 と x2 を入れ替える", '"P = ("+fm(X1)+", "+fm(X2)', '"P = ("+fm(X2)+", "+fm(X1)'),
    ("P の丸を描く位置を変える", 'pDot.setAttribute("cy",q[1]);', 'pDot.setAttribute("cy",q[1]+15);'),
    ("x3 のスライダーの表示を変える", 's3l.textContent="x₃ = "+fm(X3);', 's3l.textContent="x₃ = "+fm(-X3);'),
    ("核の式のラベルを変える", "ker f：x₁ + x₂ + x₃ = 0", "ker f：x₁ + x₂ − x₃ = 0"),
    ("次元の表示を変える", "dim(Im f) = 1 ，3 = 2 + 1", "dim(Im f) = 2 ，3 = 2 + 1"),
]

SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


def f_of(p):
    return sp.nsimplify(F_EXPR.subs({X1: p[0], X2: p[1], X3: p[2]}), rational=True)


class S39(FigureCase):
    FID = "S39-1"

    # ---- 読む ----
    def read(self):
        """画面の P の座標と f(P)（小数 1 桁）。"""
        m = re.fullmatch(r"P = \(([-\d.]+), ([-\d.]+), ([-\d.]+)\) f\(P\) = ([-\d.]+)", self.text("#read"))
        self.assertIsNotNone(m, f"読み取りの欄が読めない: {self.text('#read')!r}")
        return [sp.Rational(g) for g in m.groups()[:3]], sp.Rational(m.group(4))

    def proj(self):
        """描いた軸から、空間の点 → SVG の点 の対応を作る。"""
        o = self.attrs('#sv circle[r="2.5"]', ["cx", "cy"])[0]
        o = (o["cx"], o["cy"])
        axes = self.lines('#sv line[stroke="#111"]')
        self.assertEqual(len(axes), 3, "軸が 3 本ない")
        cols = []
        for a in axes:
            self.assertClose([a["x1"], a["y1"]], o, 1e-6, "軸が原点から出ていない")
            cols.append(((a["x2"] - o[0]) / BOX, (a["y2"] - o[1]) / BOX))

        def to_svg(p):
            return (o[0] + sum(float(p[i]) * cols[i][0] for i in range(3)),
                    o[1] + sum(float(p[i]) * cols[i][1] for i in range(3)))
        return to_svg, o, cols

    def p_center(self):
        d = self.attrs('#sv circle[r="7"]', ["cx", "cy"])
        self.assertEqual(len(d), 1)
        return d[0]["cx"], d[0]["cy"]

    def number_line(self):
        """数直線の目盛り：（数の値 → y）の一次式を、目盛りの数の文字と、いちばん近い目盛りの線から作る。"""
        ticks = [l for l in self.lines('#sl line[stroke="#111"]') if abs(l["y1"] - l["y2"]) < 1e-9]
        labels = []
        texts = self.page.locator('#sl text[fill="#111"]').evaluate_all(
            "els => els.map(e => [e.textContent, +e.getAttribute('y')])")
        for s, y in texts:
            s = norm(s)
            if re.fullmatch(r"-?\d+", s):
                ty = min(ticks, key=lambda l: abs(l["y1"] - y))["y1"]
                labels.append((int(s), ty))
        return ticks, labels

    def value_to_y(self, labels):
        (v0, y0), (v1, y1) = labels[0], labels[-1]
        k = (y1 - y0) / (v1 - v0)
        return lambda v: y0 + k * (float(v) - v0)

    def check_state(self, where=""):
        """どの状態でも成り立つこと：f(P) の値・メッセージ・P の丸・数直線の印・縦の線・スライダーの表示。"""
        p, fv = self.read()
        want = f_of(p)
        # 画面の座標は 0.1 きざみの正確な値（小数 1 桁で表示）なので、和も正確に一致する
        self.assertEqual(fv, want, f"{where} f(P) の表示が x1 + x2 + x3 と違う: P={p}")
        msg = self.text("#msg")
        if want == 0:
            self.assertIn("f(P) =", msg, f"{where} f(P) = 0 なのに核のメッセージが無い")
            self.assertIn("ker f", msg)
        else:
            self.assertEqual(msg, "", f"{where} f(P) = {want} なのに核のメッセージが出た")
        # スライダーの表示と、x3 の値
        self.assertEqual(sp.Rational(self.text("#s3l").translate(SUB).split("=")[1].strip()), p[2], f"{where} x3 の表示")
        self.assertEqual(sp.Rational(self.page.locator("#s3").input_value(), 10), p[2], f"{where} スライダーの値")
        # 描いた P：描いた軸で座標を組んだ位置（属性は丸めていない数なので 0.01 で十分）
        to_svg, o, cols = self.proj()
        self.assertClose(self.p_center(), to_svg(p), 0.01, f"{where} P の丸の位置")
        # 数直線の印：目盛りから読んだ位置が f(P)
        ticks, labels = self.number_line()
        y_of = self.value_to_y(labels)
        m = self.attrs("#sl circle", ["cy"])[0]["cy"]
        self.assertClose(m, y_of(want), 0.01, f"{where} 数直線の印の位置")
        t = self.lines('#sl line[stroke="#c62828"]')[0]
        self.assertClose([t["y1"], t["y2"]], [y_of(want)] * 2, 0.01, f"{where} 数直線の赤い目盛り")
        # SVG の文字は inner_text で読めないので textContent で読む
        marks = [norm(t) for t in self.page.locator('#sl text[fill="#c62828"]').all_text_contents()]
        self.assertEqual(len(marks), 1, f"{where} 数直線の印の数の文字が 1 つでない: {marks}")
        self.assertEqual(sp.Rational(marks[0]), want, f"{where} 数直線の印の数")
        self.assertLessEqual(abs(want), LINE_MAX, f"{where} f(P) が数直線の外")
        # P から板への縦の線：x3 の向きで、長さが f(P)（足は (x1, x2, −(x1+x2)) で板の上）
        drop = self.lines('#sv line[stroke="#c62828"]')[0]
        foot = self.attrs('#sv circle[r="3.5"]', ["cx", "cy", "opacity"])[0]
        if want != 0 and abs(p[0] + p[1]) <= BOX:
            self.assertEqual(drop["opacity"], 1, f"{where} 縦の線が見えない")
            self.assertEqual(foot["opacity"], 1)
            self.assertClose([drop["x1"], drop["y1"]], self.p_center(), 0.01, f"{where} 縦の線が P から出ていない")
            self.assertClose([drop["x2"] - drop["x1"], drop["y2"] - drop["y1"]],
                             [-float(want) * cols[2][0], -float(want) * cols[2][1]], 0.01, f"{where} 縦の線の向き・長さ")
            foot_p = (p[0], p[1], -(p[0] + p[1]))
            self.assertEqual(f_of(foot_p), 0)
            self.assertClose([foot["cx"], foot["cy"]], to_svg(foot_p), 0.01, f"{where} 縦の線の足")
        elif want == 0:
            self.assertEqual(drop["opacity"], 0, f"{where} 板の上なのに縦の線が見える")
        return p, want

    # ---- 動かす ----
    def drag_to(self, x1, x2):
        """P を、画面上で (x1, x2, いまの x3) の位置へドラッグする。"""
        p, _ = self.read()
        to_svg, _, _ = self.proj()
        start = self.svg_to_page("#sv", *self.p_center())
        end = self.svg_to_page("#sv", *to_svg((x1, x2, p[2])))
        self.drag(start, end)

    # ---- テスト ----
    def test_textbook_values(self):
        # 核の次元 = 3 − 階数、像の次元 = 階数（定理A.4）
        self.assertEqual(F_EXPR, X1 + X2 + X3)
        self.assertEqual(F_ROW.rank(), 1)
        self.assertEqual(len(F_ROW.nullspace()), 2)
        for v in F_ROW.nullspace():
            self.assertEqual((F_ROW * v)[0], 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("核", self.text("h1"))
        self.assertIn("見るポイント：この平面上の点はすべて 0 に移る（核）、移った先は数直線（像）", body)
        # 次元の行：表示の数が、行列から計算した次元と同じ
        m = re.search(r"dim\(ker f\) = (\d+) ，dim\(Im f\) = (\d+) ，(\d+) = (\d+) \+ (\d+)", self.text(".dim"))
        self.assertIsNotNone(m, self.text(".dim"))
        n, dk, di = F_ROW.cols, len(F_ROW.nullspace()), F_ROW.rank()
        self.assertEqual([int(g) for g in m.groups()], [dk, di, n, dk, di])
        # 核の式のラベル：x1 + x2 + x3 = 0 と同じ式
        lab = [t for t in self.svg_text("#sv") if t.startswith("ker f")]
        self.assertEqual(len(lab), 1)
        lhs, rhs = lab[0].translate(SUB).split("：")[1].split("=")
        self.assertEqual(sp.expand(sp.sympify(lhs) - sp.sympify(rhs) - F_EXPR), 0, f"核のラベル: {lab[0]!r}")
        self.assertIn("Im f", self.svg_text("#sl"))

    def test_axes_and_axis_names(self):
        to_svg, o, cols = self.proj()
        # 奥の半分の軸（破線）が、手前の軸のちょうど反対向き：軸が −3〜3
        back = self.lines('#sv line[stroke="#888"]')
        self.assertEqual(len(back), 3)
        for i in range(3):
            want = (o[0] - BOX * cols[i][0], o[1] - BOX * cols[i][1])
            self.assertTrue(any(abs(b["x2"] - want[0]) < 0.01 and abs(b["y2"] - want[1]) < 0.01 for b in back),
                            f"x{i + 1} 軸の奥の半分が無い")
        # 軸の名前 xi は、i 番目の軸の先にいちばん近い
        names = self.page.locator("#sv text").evaluate_all(
            "els => els.map(e => [e.textContent, +e.getAttribute('x'), +e.getAttribute('y')])")
        tips = [to_svg([BOX if j == i else 0 for j in range(3)]) for i in range(3)]
        for i in range(3):
            got = [(x, y) for s, x, y in names if norm(s) == f"x{i + 1}"]
            self.assertEqual(len(got), 1, f"x{i + 1} の名前")
            near = min(range(3), key=lambda k: (tips[k][0] - got[0][0]) ** 2 + (tips[k][1] - got[0][1]) ** 2)
            self.assertEqual(near, i, f"x{i + 1} の名前が別の軸の先にある")

    def test_plane_is_kernel_hexagon(self):
        # 板 = 平面 x1 + x2 + x3 = 0 を立方体 [−3, 3]^3 で切った六角形。頂点を Python で求める
        verts = set()
        for p in itertools.product(range(-BOX, BOX + 1), repeat=3):
            if f_of(p) == 0 and sum(abs(c) == BOX for c in p) >= 2:
                verts.add(p)
        self.assertEqual(len(verts), 6)
        to_svg, _, _ = self.proj()
        pts = self.page.locator("#sv polygon").first.get_attribute("points").split()
        got = [tuple(float(c) for c in s.split(",")) for s in pts]
        self.assertEqual(len(got), 6, "板の頂点の数")
        # 点の座標は小数 1 桁に丸めてある：誤差は各成分 0.05 まで
        for v in verts:
            w = to_svg(v)
            self.assertTrue(any(abs(g[0] - w[0]) <= 0.06 and abs(g[1] - w[1]) <= 0.06 for g in got),
                            f"板の頂点 {v} が描いてない: {got}")

    def test_number_line_ticks(self):
        ticks, labels = self.number_line()
        self.assertEqual(sorted(v for v, _ in labels), [-6, -3, 0, 3, 6], "数直線の目盛りの数")
        labels.sort()
        y_of = self.value_to_y(labels)
        for v, y in labels:  # 数の文字が、等間隔の目盛りにそろう
            self.assertClose(y, y_of(v), 0.01, f"目盛り {v}")
        self.assertLess(y_of(1), y_of(0), "上が正でない")
        ys = sorted(round(l["y1"], 6) for l in ticks)
        self.assertEqual(len(ys), 2 * LINE_MAX + 1, "目盛りの線の数")
        self.assertClose(ys, [y_of(v) for v in range(LINE_MAX, -LINE_MAX - 1, -1)], 0.01, "1 きざみの目盛り")

    def test_initial_state(self):
        p, fv = self.check_state("最初")
        self.assertEqual(p, [1, 1, 1])  # 計画：最初は (1, 1, 1)
        self.assertEqual(fv, 3)
        self.assertEqual(self.page.locator('#sv circle[r="2.6"]').count(), 0)

    def test_x3_slider(self):
        # x1 = x2 = 1 のまま x3 を動かす：両端・途中・板の上（x3 = −2 で f = 0）
        for v in (-30, -25, -21, -20, -19, -5, 0, 7, 10, 23, 30):
            self.set_range("#s3", v)
            p, fv = self.check_state(f"x3={v / 10}")
            self.assertEqual(p, [1, 1, sp.Rational(v, 10)])
            self.assertEqual(fv, 2 + sp.Rational(v, 10))
        self.set_range("#s3", -20)
        self.assertNotEqual(self.text("#msg"), "")

    def test_drag_moves_p_and_values(self):
        # P がドラッグした所へ動き（1 px ≒ 0.04 なので、0.1 きざみに丸めて ±0.1）、表示・印・線がそろう
        for x1, x2 in ((2.0, -1.0), (-1.5, 2.5), (0.3, 0.6), (-2.0, -2.0), (2.5, 2.5), (-3.0, 1.2)):
            self.drag_to(x1, x2)
            p, fv = self.check_state(f"ドラッグ ({x1}, {x2})")
            self.assertClose([p[0], p[1]], [x1, x2], 0.11, "ドラッグした位置")
            self.assertEqual(p[2], 1)

    def test_on_plane_kernel_and_trail(self):
        # x3 = 1 で (−0.5, −0.5) は板の上：f = 0、メッセージ、板の上に点が残る
        self.drag_to(-0.5, -0.5)
        p, fv = self.check_state("板の上")
        self.assertEqual(fv, 0)
        self.assertEqual(sum(p), 0)
        hits = self.attrs('#sv circle[r="2.6"]', ["cx", "cy"])
        self.assertEqual(len(hits), 1, "板に乗った点が記録されない")
        self.assertClose([hits[0]["cx"], hits[0]["cy"]], self.p_center(), 0.01, "記録した点の位置")
        # 板から離れると f ≠ 0、記録は増えない
        self.drag_to(1.0, 0.5)
        p, fv = self.check_state("板から離れた")
        self.assertNotEqual(fv, 0)
        self.assertEqual(self.page.locator('#sv circle[r="2.6"]').count(), 1)
        # 別の板の上の点：x3 をスライダーで −1.5 に
        self.set_range("#s3", -15)
        p, fv = self.check_state("スライダーで板の上")
        self.assertEqual(fv, 0)
        self.assertEqual(self.page.locator('#sv circle[r="2.6"]').count(), 2)

    def test_near_plane_snaps_onto_it(self):
        # f(P) が ±0.1 のときは板に乗せる：板の近く（f ≒ 0.05）へドラッグすると f = 0 になる
        self.drag_to(-0.95, -0.0)
        p, fv = self.check_state("板の近く")
        self.assertEqual(fv, 0)
        self.assertClose([p[0], p[1]], [-0.95, 0.0], 0.21, "吸着した位置")
        # 板から 0.4 離れた所では吸着しない
        self.drag_to(-0.6, 0.0)
        p, fv = self.check_state("板から 0.4")
        self.assertNotEqual(fv, 0)

    def test_number_line_limit(self):
        # f(P) が数直線（−6〜6）を出ないように x3 が止まる
        self.drag_to(2.5, 2.5)
        p, fv = self.check_state("端")
        self.set_range("#s3", 30)
        p, fv = self.check_state("x3 を上の端へ")
        self.assertLessEqual(fv, LINE_MAX)
        self.drag_to(-2.5, -2.5)
        self.set_range("#s3", -30)
        p, fv = self.check_state("x3 を下の端へ")
        self.assertGreaterEqual(fv, -LINE_MAX)


if __name__ == "__main__":
    unittest.main()
