"""S25-1「3本目が平面に乗ると1次従属」：教科書の 2 つの例
  例1 a1 = (0,1,1), a2 = (1,0,1), a3 = (1,1,0)（1 次独立、行列式 2）
  例2 a1 = (2,-1,0), a2 = (3,0,-1), a3 = (0,3,-2)（1 次従属、3a1 - 2a2 + a3 = 0）
を 3 次元の斜めの図で見せる。期待する値は、これらの数から Python（sympy）で計算する。

描いた図の読み方：図は平行投影なので、画面の点 = 原点 + Σ p_i × (軸の線の半分のベクトル)/AX（AX は軸の長さ）。
軸の線（x, y, z の順の灰色の破線）から投影を読み、視点を変えた 2 つの画面から各点の 3 次元の座標を最小二乗で復元して、
教科書の数と比べる（AX は図の縮尺の決めごとなので、3 本のベクトル全体で 1 つの倍率として当てはめる）。

検査していないこと：
- 「行列式が 0 になる瞬間」の途中の動き（例の切り替えの 0.65 秒の変形の途中）：途中の図は教科書の数ではなく、
  上の表示は切り替えた先の例のものなので、途中の値には正解が無い。始めと終わりの状態で確かめる。
- 板の大きさ（どこまで描くか）：計画に決まりが無い。板が a1, a2 の張る平面の上にあることは確かめる。
- 文字の位置・色そのもの（決まりにより検査しない。ラベルがどの矢印の名前かは、最も近い矢印の先で確かめる）。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, num

# 教科書の 2 つの例（列ベクトル a1, a2, a3）
EX1 = [sp.Matrix([0, 1, 1]), sp.Matrix([1, 0, 1]), sp.Matrix([1, 1, 0])]
EX2 = [sp.Matrix([2, -1, 0]), sp.Matrix([3, 0, -1]), sp.Matrix([0, 3, -2])]
REL = (3, -2, 1)  # 例2 の関係 3a1 - 2a2 + a3 = 0 の係数（test_textbook_values で確かめる）

BLUE, RED = "#14509b", "#b3401a"
ANIM_MS = 2700  # 例2 への切り替え：変形 0.65 秒 + 経路 1.5 秒 + 余裕
# 3 次元の座標の許容誤差（教科書の座標の単位）：画面の座標は 0.1 px 単位の丸め（±0.05 px）。
# 例2 の縮尺は 1 単位 ≈ 15 px なので、1 点で ±0.004 単位、軸の読みの誤差と復元の条件数（数倍）を見込んで 0.05。
# 壊し方はどれも 1 単位前後ずれるので、十分に分けられる。
TOL3 = 0.05

MUTATIONS = [
    ("例1 の a3 の成分を変える", "[[0,1,1],[1,0,1],[1,1,0]]", "[[0,1,1],[1,0,1],[1,1,1]]"),
    ("例2 の a3 の成分を変える", "[[2,-1,0],[3,0,-1],[0,3,-2]]", "[[2,-1,0],[3,0,-1],[0,3,-1]]"),
    ("行列式の計算の符号を変える", "- c2[0]*(c1[1]*c3[2]-c1[2]*c3[1])", "+ c2[0]*(c1[1]*c3[2]-c1[2]*c3[1])"),
    ("関係式の表示の係数を変える", "'₁ − 2'+A+'₂", "'₁ − 3'+A+'₂"),
    ("経路の 2 本目の係数を変える", "add(mul(a1,3),mul(a2,-2)),[0,0,0]]", "add(mul(a1,3),mul(a2,-1)),[0,0,0]]"),
    ("経路のラベルの係数を変える", "names=['3a₁','−2a₂','a₃']", "names=['3a₁','−3a₂','a₃']"),
    ("板の上の足（a3 の正射影）を変える", "mul(v,dot(a3,v))", "mul(v,dot(a3,u))"),
    ("板を a1, a3 の張る平面にする", "v=unit(sub(a2,mul(u,dot(a2,u))))", "v=unit(sub(a3,mul(u,dot(a3,u))))"),
    ("「独立」「従属」の判定の表示を入れ替える", "' ≠ 0 → 1次独立'", "' ≠ 0 → 1次従属'"),
    ("ボタンの表示を入れ替える", "(idx===0?'例2（従属）':'例1（独立）')", "(idx===0?'例1（独立）':'例2（従属）')"),
]


def pts(s: str) -> list[tuple[float, float]]:
    v = [float(t) for t in re.split(r"[ ,]+", s.strip())]
    return [(v[i], v[i + 1]) for i in range(0, len(v), 2)]


def solve3(m, b):
    """3x3 の連立方程式（ガウスの消去法、部分ピボット）。"""
    a = [list(m[i]) + [b[i]] for i in range(3)]
    for c in range(3):
        r = max(range(c, 3), key=lambda i: abs(a[i][c]))
        a[c], a[r] = a[r], a[c]
        for i in range(3):
            if i != c:
                f = a[i][c] / a[c][c]
                a[i] = [x - f * y for x, y in zip(a[i], a[c])]
    return [a[i][3] / a[i][i] for i in range(3)]


def vec(m) -> list[float]:
    return [float(x) for x in m]


class S25(FigureCase):
    FID = "S25-1"

    # ---- 読む ----
    def view(self) -> dict:
        """1 つの視点の画面：原点、軸の半分のベクトル（x, y, z）、矢印の先、板の角、足、経路の先、ラベル。"""
        axes = [l for l in self.attrs("#svg line", ["x1", "y1", "x2", "y2", "stroke"]) if l["stroke"] == "#888"]
        self.assertEqual(len(axes), 3, "座標軸が 3 本ない")
        O = ((axes[0]["x1"] + axes[0]["x2"]) / 2, (axes[0]["y1"] + axes[0]["y2"]) / 2)
        for a in axes:  # 3 本の軸の中点はどれも原点
            self.assertClose(((a["x1"] + a["x2"]) / 2, (a["y1"] + a["y2"]) / 2), O, 0.11, "軸の中点")
        ax = [((a["x2"] - a["x1"]) / 2, (a["y2"] - a["y1"]) / 2) for a in axes]
        # 軸の名前：x, y, z のラベルが、それぞれの軸の + 側の端のそばにある（− 側の端より近く、離れすぎていない）。
        # 「6 つの端のうち自分の + 側が最も近い」かどうかは axis_named に残し、two_views で 2 つの視点を合わせて確かめる：
        # 2 本の軸が画面でほぼ重なる視点では、正しい図でも隣の軸の端の方が数 px 近くなることがあるため。
        labs = self.attrs("#svg text", ["x", "y", "font-size"])
        texts = [norm(t) for t in self.page.locator("#svg text").all_text_contents()]
        ends = [(O[0] + s * a[0], O[1] + s * a[1]) for a in ax for s in (1, -1)]
        axis_named = {}
        for i, name in enumerate("xyz"):
            self.assertEqual(texts.count(name), 1, f"軸のラベル {name} が 1 つでない")
            k = texts.index(name)
            c = (labs[k]["x"], labs[k]["y"] - labs[k]["font-size"] * 0.36)
            d = [math.dist(c, e) for e in ends]
            # ラベルは端の少し外に置いてある（文字の大きさ 13 px）。45 px より離れていたら、その端の名前には見えない
            self.assertLess(d[2 * i], 45, f"軸のラベル {name} が自分の軸の + 側の端から離れている")
            self.assertLess(d[2 * i], d[2 * i + 1], f"軸のラベル {name} が自分の軸の − 側にある")
            axis_named[name] = min(range(6), key=lambda e: d[e]) == 2 * i
        polys = self.attrs("#svg polygon", ["points", "fill", "fill-opacity"])
        plane = [pts(p["points"]) for p in polys if len(pts(p["points"])) == 4]
        heads = [(pts(p["points"])[0], p["fill"]) for p in polys if len(pts(p["points"])) == 3]
        circles = self.attrs("#svg circle", ["cx", "cy", "r", "fill"])
        foot = [(c["cx"], c["cy"]) for c in circles if c["fill"] == "#fff"]
        dot = [(c["cx"], c["cy"]) for c in circles if c["fill"] == "#111"]
        gapline = [l for l in self.lines("#svg line") if l["stroke-dasharray"] == "3 3"]
        labels = {}
        for t, l in zip(texts, labs):
            labels.setdefault(t, []).append((l["x"], l["y"] - l["font-size"] * 0.36))
        return dict(O=O, ax=ax, plane=plane, heads=heads, foot=foot, dot=dot, gap=gapline, labels=labels, axis_named=axis_named)

    def two_views(self, wait_after_click: int | None = None):
        """最初の視点と、ドラッグで回した視点。"""
        v1 = self.view()
        b = self.page.locator("#svg").bounding_box()
        cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.drag((cx - 40, cy - 20), (cx + 30, cy + 15))
        v2 = self.view()
        self.assertGreater(max(math.dist(p, q) for p, q in zip(v1["ax"], v2["ax"])), 10, "ドラッグで視点が回らない")
        # 軸の名前が入れ替わっていない：どの軸も、2 つの視点のどちらかでは「6 つの端のうち自分の + 側が最も近い」
        for name in "xyz":
            self.assertTrue(v1["axis_named"][name] or v2["axis_named"][name],
                            f"軸のラベル {name} が、どちらの視点でも自分の軸の + 側の端に最も近くない")
        return v1, v2

    def p3(self, v1, v2, q1, q2) -> list[float]:
        """2 つの画面の点から 3 次元の点（軸の長さ AX を 1 とした単位）を最小二乗で復元し、ずれ（px）も返す。"""
        rows, rhs = [], []
        for v, q in ((v1, q1), (v2, q2)):
            for c in range(2):
                rows.append([v["ax"][i][c] for i in range(3)])
                rhs.append(q[c] - v["O"][c])
        m = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
        b = [sum(r[i] * y for r, y in zip(rows, rhs)) for i in range(3)]
        w = solve3(m, b)
        res = max(abs(sum(r[i] * w[i] for i in range(3)) - y) for r, y in zip(rows, rhs))
        # 2 つの画面が同じ 3 次元の点の投影になっている（丸め ±0.05 px が数か所 → 0.4 px まで）
        self.assertLess(res, 0.4, "2 つの視点の画面が、同じ 3 次元の点の投影になっていない")
        return w

    def arrows3(self, v1, v2):
        """原点から出る 3 本の矢印（青、青、赤の順）の先を 3 次元に復元。"""
        h1, h2 = v1["heads"][:3], v2["heads"][:3]
        self.assertEqual([c for _, c in h1], [BLUE, BLUE, RED], "a1, a2（青）と a3（赤）の矢印")
        return [self.p3(v1, v2, h1[k][0], h2[k][0]) for k in range(3)]

    def fit_scale(self, got, want) -> float:
        """3 次元に復元した点（AX を 1 とした単位）を教科書の単位に直す倍率を、3 本のベクトル全体で 1 つ当てはめる。"""
        num_ = sum(g * float(w) for G, W in zip(got, want) for g, w in zip(G, W))
        den = sum(float(w) ** 2 for W in want for w in W)
        k = num_ / den
        self.assertGreater(k, 0)
        return k

    def check_vectors(self, v1, v2, ex):
        got = self.arrows3(v1, v2)
        k = self.fit_scale(got, ex)
        for n, (g, w) in enumerate(zip(got, ex), 1):
            self.assertClose([x / k for x in g], vec(w), TOL3, f"描いた a{n}")
        return k

    def check_plane(self, v1, v2, ex, k):
        """板の 4 つの角が a1, a2 の張る平面の上（a1 × a2 に直交）にあり、板が平らにつぶれていない。"""
        self.assertEqual(len(v1["plane"]), 1)
        n = ex[0].cross(ex[1])
        n = vec(n / n.norm())
        corners = [[x / k for x in self.p3(v1, v2, a, b)] for a, b in zip(v1["plane"][0], v2["plane"][0])]
        for c in corners:
            self.assertLess(abs(sum(a * b for a, b in zip(c, n))), TOL3 * 2, "板の角が a1, a2 の張る平面の外")
        d1 = [a - b for a, b in zip(corners[1], corners[0])]
        d2 = [a - b for a, b in zip(corners[3], corners[0])]
        cr = [d1[1] * d2[2] - d1[2] * d2[1], d1[2] * d2[0] - d1[0] * d2[2], d1[0] * d2[1] - d1[1] * d2[0]]
        self.assertGreater(math.hypot(*cr), 1.0, "板がつぶれている")
        return corners, n

    def info(self) -> list[str]:
        return [norm(t) for t in self.page.locator("#info > div").all_inner_texts()]

    def nearest_label(self, v, name, targets: list[tuple[float, float]], want: int):
        c = v["labels"][name]
        for p in c:
            j = min(range(len(targets)), key=lambda i: math.dist(p, targets[i]))
            if j == want:
                return
        self.fail(f"ラベル {name} が自分の矢印の近くに無い")

    def to_ex2(self):
        self.click("#btn", wait_ms=ANIM_MS)

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う数そのものを確かめる
        self.assertEqual(sp.Matrix.hstack(*EX1).det(), 2)
        self.assertEqual(sp.Matrix.hstack(*EX2).det(), 0)
        self.assertEqual(sum((c * a for c, a in zip(REL, EX2)), sp.zeros(3, 1)), sp.zeros(3, 1))
        self.assertEqual(sp.Matrix.hstack(*EX2).nullspace()[0].normalized(), sp.Matrix(REL).normalized())

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("3本目が平面に乗ると1次従属", body)
        self.assertIn("見るポイント：3本目が他の2本の張る平面に乗った瞬間、行列式が 0 になる", body)
        self.assertIn("a₁, a₂ の張る平面", " ".join(self.svg_text("#svg")))

    def test_example1_text(self):
        lines = self.info()
        self.assertTrue(lines[0].startswith("例1（独立）："), lines)
        det = num(lines[0].split("=")[1])
        self.assertEqual(det, float(sp.Matrix.hstack(*EX1).det()))
        self.assertTrue(lines[0].endswith("≠ 0 → 1次独立"), lines)
        self.assertNotIn("従属", lines[0])
        self.assertEqual(lines[1], "a₃ は板から飛び出している")
        self.assertEqual(self.text("#btn"), "例2（従属）に切り替え")

    def test_example1_drawing(self):
        v1, v2 = self.two_views()
        k = self.check_vectors(v1, v2, EX1)
        corners, n = self.check_plane(v1, v2, EX1, k)
        a3 = vec(EX1[2])
        # a3 は板から離れている（板からの距離 = |a3・n|）
        dist = abs(sum(a * b for a, b in zip(a3, n)))
        self.assertGreater(dist, 0.5)
        # 板の上の足：a3 の a1, a2 の張る平面への正射影（sympy で計算）
        M = sp.Matrix.hstack(EX1[0], EX1[1])
        foot = vec(M * (M.T * M).inv() * M.T * EX1[2])
        self.assertEqual(len(v1["foot"]), 1, "板の上の足の点が無い")
        f3 = [x / k for x in self.p3(v1, v2, v1["foot"][0], v2["foot"][0])]
        self.assertClose(f3, foot, TOL3, "板の上の足")
        # 「飛び出し」の破線は、足から a3 の先まで
        for v in (v1, v2):
            self.assertEqual(len(v["gap"]), 1)
            g = v["gap"][0]
            self.assertClose((g["x1"], g["y1"]), v["foot"][0], 0.11, "飛び出しの線の始め")
            self.assertClose((g["x2"], g["y2"]), v["heads"][2][0], 0.11, "飛び出しの線の終わり（a3 の先）")
        self.assertIn("飛び出し", v1["labels"])
        # ラベル a1, a2, a3 は、それぞれ自分の矢印の先の近く
        for v in (v1, v2):
            tips = [h[0] for h in v["heads"][:3]]
            for i, name in enumerate(("a₁", "a₂", "a₃")):
                self.nearest_label(v, name, tips, i)

    def test_example2_text(self):
        self.to_ex2()
        lines = self.info()
        self.assertTrue(lines[0].startswith("例2（従属）："), lines)
        self.assertEqual(num(lines[0].split("=")[1]), float(sp.Matrix.hstack(*EX2).det()))
        self.assertTrue(lines[0].endswith("= 0 → 1次従属"), lines)
        self.assertNotIn("独立", lines[0])
        # 関係式：表示の係数で a1, a2, a3 を組むと 0 になる
        m = re.fullmatch(r"a₃ は板の上：(-?\d*)a₁ ([+-]) (\d*)a₂ ([+-]) (\d*)a₃ = 0", lines[1])
        self.assertIsNotNone(m, lines[1])
        c1 = int(m.group(1)) if m.group(1) not in ("", "-") else (1 if m.group(1) == "" else -1)
        c2 = int(m.group(3) or 1) * (1 if m.group(2) == "+" else -1)
        c3 = int(m.group(5) or 1) * (1 if m.group(4) == "+" else -1)
        self.assertEqual(c1 * EX2[0] + c2 * EX2[1] + c3 * EX2[2], sp.zeros(3, 1), "表示の関係式が成り立たない")
        self.assertEqual((c1, c2, c3), REL)
        self.assertEqual(self.text("#btn"), "例1（独立）に切り替え")

    def test_example2_drawing_a3_on_the_plane(self):
        self.to_ex2()
        v1, v2 = self.two_views()
        k = self.check_vectors(v1, v2, EX2)
        corners, n = self.check_plane(v1, v2, EX2, k)
        # 描いた a3 の先が、描いた板の平面の上
        a3 = [x / k for x in self.p3(v1, v2, v1["heads"][2][0], v2["heads"][2][0])]
        self.assertLess(abs(sum(a * b for a, b in zip(a3, n))), TOL3, "従属の例で a3 が板から離れている")
        # 1 枚の画面でも、描いた a3 = -3 a1 + 2 a2（投影は線形なので、どの視点でも成り立つ）
        for v in (v1, v2):
            O = v["O"]
            t = [(h[0][0] - O[0], h[0][1] - O[1]) for h in v["heads"][:3]]
            want = [-(REL[0] * t[0][c] + REL[1] * t[1][c]) / REL[2] for c in range(2)]
            # 先の位置は ±0.05 px、3 + 2 + 1 本分の丸めで 0.35 px
            self.assertClose(t[2], want, 0.35, "描いた a3 と -3a1 + 2a2")
            # 飛び出しの線・足は無い
            self.assertEqual(v["gap"], [])
            self.assertEqual(v["foot"], [])
            self.assertNotIn("飛び出し", v["labels"])

    def test_example2_path_closes(self):
        self.to_ex2()
        v1, v2 = self.two_views()
        k = self.check_vectors(v1, v2, EX2)
        h1, h2 = v1["heads"][3:], v2["heads"][3:]
        self.assertEqual(len(h1), 3, "3a1 → -2a2 → a3 の経路の矢印が 3 本ない")
        self.assertEqual([c for _, c in h1], [BLUE, BLUE, RED])
        a1, a2, a3 = (vec(a) for a in EX2)
        want = [
            [REL[0] * x for x in a1],                                   # 3a1 の先
            [REL[0] * x + REL[1] * y for x, y in zip(a1, a2)],          # 3a1 - 2a2 の先
            [REL[0] * x + REL[1] * y + REL[2] * z for x, y, z in zip(a1, a2, a3)],  # + a3 で原点に戻る
        ]
        self.assertEqual(want[2], [0.0, 0.0, 0.0])
        got = [[x / k for x in self.p3(v1, v2, h1[i][0], h2[i][0])] for i in range(3)]
        for i in range(3):
            # 3a1 - 2a2 は長さ 3.6 程度なので、許容誤差を 2 倍に
            self.assertClose(got[i], want[i], TOL3 * 2, f"経路の {i + 1} 本目の先")
        # 3 本目の矢印は a3 そのもの（平行移動）：始め（2 本目の先）から終わり（原点）までが描いた a3
        for v in (v1, v2):
            O, tips = v["O"], [h[0] for h in v["heads"]]
            seg3 = (tips[5][0] - tips[4][0], tips[5][1] - tips[4][1])
            self.assertClose(seg3, (tips[2][0] - O[0], tips[2][1] - O[1]), 0.15, "経路の 3 本目と a3")
            self.assertClose(tips[5], O, 0.11, "経路が原点に戻る")
            self.assertEqual(len(v["dot"]), 1)
            self.assertClose(v["dot"][0], O, 0.11, "閉じた印が原点")
            # 経路の 1 本目は原点から出る
            starts = [l for l in self.lines("#svg line") if l["stroke-dasharray"] == "2 4"]
            self.assertClose((starts[0]["x1"], starts[0]["y1"]), O, 0.11)
        # 経路のラベル：表示の係数が関係式と同じで、それぞれ自分の区間の近く
        names = [f"{REL[0]}a₁", f"-{-REL[1]}a₂", "a₃"]  # norm が全角のマイナスを半角にしている
        for v in (v1, v2):
            tips = [v["O"]] + [h[0] for h in v["heads"][3:]]
            mids = [((tips[i][0] + tips[i + 1][0]) / 2, (tips[i][1] + tips[i + 1][1]) / 2) for i in range(3)]
            for i, name in enumerate(names):
                self.assertIn(name, v["labels"], f"経路のラベル {name} が無い")
                if name != "a₃":  # a₃ は矢印のラベルと同じ文字なので、近い方を探す
                    self.nearest_label(v, name, mids, i)
            self.assertEqual(len(v["labels"]["a₃"]), 2)

    def test_switch_back_to_example1(self):
        self.to_ex2()
        self.click("#btn", wait_ms=1000)
        lines = self.info()
        self.assertTrue(lines[0].startswith("例1（独立）："), lines)
        self.assertEqual(num(lines[0].split("=")[1]), 2.0)
        self.assertEqual(self.text("#btn"), "例2（従属）に切り替え")
        v1, v2 = self.two_views()
        self.check_vectors(v1, v2, EX1)
        self.assertEqual(len(v1["heads"]), 3, "例1 に戻っても経路が残っている")
        self.assertEqual(v1["dot"], [])


if __name__ == "__main__":
    unittest.main()
