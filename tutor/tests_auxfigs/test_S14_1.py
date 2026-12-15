"""S14-1「x 軸のまわりの回転」：本文の例の表現行列 (1 0 0; 0 cosθ −sinθ; 0 sinθ cosθ) で、点 P(2, 2, 1)（図の計画の点）を
x 軸のまわりに θ 回転した像 Q(u, v, w)。期待する値は、この行列と P から Python で計算する。

描いた図は、描いた 3 本の座標軸（各軸 −3〜3）を「ものさし」にして確かめる：軸の線から、空間の点 (x, y, z) が画面のどこに来るかが
決まる（平行投影なので線形）。その位置と、描いた P・Q・円・回転の弧を比べる。視点を回したあとも同じように確かめる。

検査していないこと：
- 描いた座標軸が右手系（x が手前）かどうか。平行投影の 2 次元の絵からは、奥行きの向き（手前か奥か）が決まらないため。
  回転の正の向きは「描いた y 軸から z 軸へ回る向き」（x 軸の正の向きに進む右ネジの向き）として確かめている。
- 回転の動き（アニメーション）・視点のドラッグの感じ。文字の位置・色。
"""
from __future__ import annotations

import math
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

th = sp.Symbol("theta")
R = sp.Matrix([[1, 0, 0], [0, sp.cos(th), -sp.sin(th)], [0, sp.sin(th), sp.cos(th)]])  # 本文の例の表現行列
P = sp.Matrix([2, 2, 1])  # 図の計画の点 P

RED, BLUE, BLACK = "#c0272d", "#1a56a8", "#111"

MUTATIONS = [
    ("像の v の式の符号を変える", "return [P[0], P[1]*c - P[2]*s, P[1]*s + P[2]*c];",
     "return [P[0], P[1]*c + P[2]*s, P[1]*s + P[2]*c];"),
    ("像の u を x からずらす", "return [P[0], P[1]*c - P[2]*s", "return [P[0]+P[2]*s, P[1]*c - P[2]*s"),
    ("画面の行列（一般の形）の −sin θ を sin θ にする", "<td>cos θ</td><td>−sin θ</td>", "<td>cos θ</td><td>sin θ</td>"),
    ("θ のときの行列の (2,3) 成分の符号を変える", 'getElementById("m12").textContent = fmt(-s);',
     'getElementById("m12").textContent = fmt(s);'),
    ("点 P を変える（表示はそのまま）", "var P = [2,2,1];", "var P = [2,1,2];"),
    ("画面の P の座標の表示を変える", "P(x, y, z) = (2, 2, 1)", "P(x, y, z) = (2, 1, 2)"),
    ("Q が動く円の半径を変える", "pts.push(sp([P[0], R*Math.cos(t), R*Math.sin(t)]));",
     "pts.push(sp([P[0], 2*Math.cos(t), 2*Math.sin(t)]));"),
    ("回転の軌跡を逆向きにする", "var tt = theta*j/steps;", "var tt = -theta*j/steps;"),
    ("右ネジの矢の先を逆向きにする", "rr*Math.cos(a1-0.26), rr*Math.sin(a1-0.26)", "rr*Math.cos(a1+0.26), rr*Math.sin(a1+0.26)"),
    ("θ の表示を変える", 'getElementById("th3").textContent = deg + "°";', 'getElementById("th3").textContent = (180-deg) + "°";'),
]


def want_q(deg: float) -> list[float]:
    q = R.subs(th, sp.rad(deg)) * P
    return [float(q[i]) for i in range(3)]


def pts(s: str) -> list[tuple[float, float]]:
    return [tuple(map(float, p.split(","))) for p in s.split()]


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


class S14(FigureCase):
    FID = "S14-1"

    # ---- 描いた座標軸から、空間の点 → 画面の位置 ----
    def frame(self):
        """描いた 3 本の軸（破線でない黒の線）と軸の名前の文字から、原点 O の位置と、各軸の 1 目盛りの画面上のベクトル。"""
        axes = [l for l in self.attrs("#stage line", ["x1", "y1", "x2", "y2", "stroke", "stroke-dasharray"])
                if l["stroke"] == BLACK and l["stroke-dasharray"] == "none"]
        self.assertEqual(len(axes), 3, "座標軸が 3 本でない")
        labels = {t["text"]: (t["x"], t["y"]) for t in self.page.locator("#stage text").evaluate_all(
            "els => els.map(e => ({text: e.textContent, x: +e.getAttribute('x'), y: +e.getAttribute('y')}))")}
        e, origins = {}, []
        for name in "xyz":
            lx, ly = labels[name]
            # 名前の文字に近い端が正の側（軸は −3〜3 なので、両端の差 / 6 が 1 目盛り）
            best = min(axes, key=lambda l: min(math.hypot(l["x1"] - lx, l["y1"] - ly), math.hypot(l["x2"] - lx, l["y2"] - ly)))
            if math.hypot(best["x2"] - lx, best["y2"] - ly) < math.hypot(best["x1"] - lx, best["y1"] - ly):
                plus, minus = (best["x2"], best["y2"]), (best["x1"], best["y1"])
            else:
                plus, minus = (best["x1"], best["y1"]), (best["x2"], best["y2"])
            e[name] = ((plus[0] - minus[0]) / 6, (plus[1] - minus[1]) / 6)
            origins.append(((plus[0] + minus[0]) / 2, (plus[1] + minus[1]) / 2))
        self.assertEqual(len({id(a) for a in axes}), 3)
        o = origins[0]
        for q in origins[1:]:  # 3 本の軸が原点で交わる
            self.assertLess(math.hypot(q[0] - o[0], q[1] - o[1]), 0.05, "軸の中点がそろわない")
        return o, e["x"], e["y"], e["z"]

    def to_screen(self, F, v):
        o, ex, ey, ez = F
        return (o[0] + v[0] * ex[0] + v[1] * ey[0] + v[2] * ez[0], o[1] + v[0] * ex[1] + v[1] * ey[1] + v[2] * ez[1])

    def yz_in_plane(self, F, s, x0):
        """画面の点 s を、平面 x = x0 の上の点とみて (y, z) を解く。"""
        o, ex, ey, ez = F
        r = (s[0] - o[0] - x0 * ex[0], s[1] - o[1] - x0 * ex[1])
        d = cross(ey, ez)
        return cross(r, ez) / d, cross(ey, r) / d

    def red_point(self):
        c = [d for d in self.attrs("#stage circle", ["cx", "cy", "fill"]) if d["fill"] == RED]
        self.assertEqual(len(c), 1)
        return c[0]["cx"], c[0]["cy"]

    def black_point(self):
        c = [d for d in self.attrs("#stage circle", ["cx", "cy", "r", "fill"]) if d["fill"] == BLACK and d["r"] > 3]
        self.assertEqual(len(c), 1)
        return c[0]["cx"], c[0]["cy"]

    def shown_q(self):
        return nums(self.text("#uvw"))

    # ---- 描いたものを、軸のものさしで確かめる（いまの θ・いまの視点で） ----
    def check_drawing(self, deg):
        F = self.frame()
        o, ex, ey, ez = F
        # 平行投影であること：画面の横・縦の行が、同じ長さで直交する（円が本当に円の投影になる）
        r1, r2 = (ex[0], ey[0], ez[0]), (ex[1], ey[1], ez[1])
        n1, n2 = math.sqrt(sum(a * a for a in r1)), math.sqrt(sum(a * a for a in r2))
        self.assertLess(abs(n1 - n2) / n1, 0.002, "軸の投影がゆがんでいる")
        self.assertLess(abs(sum(a * b for a, b in zip(r1, r2))) / (n1 * n2), 0.002, "軸の投影がゆがんでいる")
        q = want_q(deg)
        # 線の座標は丸めなし（px）。0.05 px は丸めの誤差より十分大きく、1 目盛り（数十 px）の 1/500 以下
        self.assertClose(self.black_point(), self.to_screen(F, [float(a) for a in P]), 0.05, "描いた P")
        self.assertClose(self.red_point(), self.to_screen(F, q), 0.05, "描いた Q")
        # O から Q への赤い矢印：O から出て、Q の向き
        arr = [l for l in self.lines("#stage line") if l["stroke"] == RED and l["stroke-dasharray"] in ("", None)]
        self.assertEqual(len(arr), 1)
        a = arr[0]
        self.assertClose((a["x1"], a["y1"]), o, 0.05, "Q の矢印の始点")
        qs = self.to_screen(F, q)
        v = (qs[0] - o[0], qs[1] - o[1])
        if math.hypot(*v) > 5:
            w = (a["x2"] - a["x1"], a["y2"] - a["y1"])
            self.assertLess(abs(cross(v, w)) / (math.hypot(*v) * math.hypot(*w)), 0.01, "Q の矢印の向き")
            self.assertGreater(v[0] * w[0] + v[1] * w[1], 0)
        # Q が動く円：x = 2 の平面で、中心が x 軸上、半径 √5（= |(y, z)| の長さ）
        circ = [p for p in self.attrs("#stage polygon", ["points", "stroke"]) if p["stroke"] == RED]
        self.assertEqual(len(circ), 1)
        angs = []
        for s in pts(circ[0]["points"]):
            y, z = self.yz_in_plane(F, s, float(P[0]))
            # 点の座標は小数 2 桁（px）：1 目盛り数十 px なので、y²+z² の誤差は 0.01 より十分小さい
            self.assertAlmostEqual(y * y + z * z, float(P[1] ** 2 + P[2] ** 2), delta=0.01, msg="円の半径が √5 でない")
            angs.append(math.atan2(z, y))
        angs.sort()
        gaps = [b - a for a, b in zip(angs, angs[1:])] + [angs[0] + 2 * math.pi - angs[-1]]
        self.assertLess(max(gaps), math.radians(10), "円が一周していない")
        # 回転の軌跡（赤い太線）：P から Q まで、x = 2 の平面の半径 √5 の円の上を、y から z へ回る向き（正の向き）に θ だけ回る
        trail = [p for p in self.attrs("#stage polyline", ["points", "stroke"]) if p["stroke"] == RED]
        self.assertEqual(len(trail), 1)
        tp = pts(trail[0]["points"])
        self.assertClose(tp[0], self.to_screen(F, [float(a) for a in P]), 0.05, "軌跡の始まりが P")
        self.assertClose(tp[-1], qs, 0.05, "軌跡の終わりが Q")
        prev, total = None, 0.0
        for s in tp:
            y, z = self.yz_in_plane(F, s, float(P[0]))
            self.assertAlmostEqual(y * y + z * z, 5.0, delta=0.01, msg="軌跡が円の上にない")
            a = math.atan2(z, y)
            if prev is not None:
                d = (a - prev + math.pi) % (2 * math.pi) - math.pi
                self.assertGreaterEqual(d, -1e-3, "軌跡が負の向きに回っている")
                total += d
            prev = a
        self.assertAlmostEqual(math.degrees(total), deg, delta=0.5, msg="軌跡の回った角が θ でない")
        # 右ネジの青い矢印：x 軸のまわりの小さな弧で、矢の先が y から z へ回る向き
        arc = [p for p in self.attrs("#stage polyline", ["points", "stroke"]) if p["stroke"] == BLUE]
        head = [p for p in self.attrs("#stage polygon", ["points", "fill"]) if p["fill"] == BLUE]
        self.assertEqual((len(arc), len(head)), (1, 1))
        ap, hp = pts(arc[0]["points"]), pts(head[0]["points"])
        tip, base = hp[0], ((hp[1][0] + hp[2][0]) / 2, (hp[1][1] + hp[2][1]) / 2)
        hd = (tip[0] - base[0], tip[1] - base[1])
        # 弧の進む向き（並び順）が、y→z の向きと同じか：弧（約 210°）を閉じた多角形の符号つき面積と、y 軸→z 軸の外積の符号
        area = sum(cross(ap[i], ap[(i + 1) % len(ap)]) for i in range(len(ap)))
        forward = (area > 0) == (cross(ey, ez) > 0)
        k = min(range(len(ap)), key=lambda i: math.hypot(ap[i][0] - tip[0], ap[i][1] - tip[1]))
        self.assertIn(k, (0, len(ap) - 1), "矢の先が弧の端にない")
        t = (ap[min(k + 1, len(ap) - 1)][0] - ap[max(k - 1, 0)][0], ap[min(k + 1, len(ap) - 1)][1] - ap[max(k - 1, 0)][1])
        dot = hd[0] * t[0] + hd[1] * t[1]
        self.assertTrue(dot > 0 if forward else dot < 0, "青い矢印の向きが y→z（右ネジの正の向き）でない")
        # 青い弧が x 軸のまわりを回っている：弧の点の平均（中心の近く）を x 軸の線の上とみて、ずれが小さい
        cx, cy = sum(p[0] for p in ap) / len(ap), sum(p[1] for p in ap) / len(ap)
        ux = ex
        dist = abs(cross((cx - o[0], cy - o[1]), ux)) / math.hypot(*ux)
        self.assertLess(dist, 0.6 * math.hypot(*ey) + 0.6 * math.hypot(*ez), "青い弧が x 軸のまわりにない")

    # ---- テスト ----
    def test_textbook_values(self):
        # 表現行列が (y, z) 平面の回転 R_θ で、x を変えない。P を回すと半径 √5 の円の上。
        for deg in (0, 30, 90, 137, 180):
            q = want_q(deg)
            self.assertAlmostEqual(q[0], 2.0)
            self.assertAlmostEqual(q[1] ** 2 + q[2] ** 2, 5.0)
        self.assertEqual(sp.simplify(R.det()), 1)
        self.assertEqual(want_q(90), [2.0, -1.0, 2.0][:1] + [float(sp.N(-1)), float(sp.N(2))])

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("x 軸のまわりの回転", body)
        self.assertIn("x は変わらず、y, z だけが Rθ で混ざる（右ネジの向きが正）", body)
        self.assertIn("青い矢印：正の回転の向き（右ネジ）", body)
        self.assertIn("u = x のまま", body)
        # 画面の P の座標が、テストの P と同じ
        ptxt = [norm(t) for t in self.page.locator("div").all_inner_texts() if norm(t).startswith("P(x, y, z) =")]
        self.assertEqual(len(ptxt), 1)
        self.assertEqual(nums(ptxt[0].split("=")[1]), [float(a) for a in P])
        # 一般の形の表現行列：(1 0 0; 0 cosθ −sinθ; 0 sinθ cosθ)
        tabs = self.page.locator("table.mat")
        rows = [norm(r) for r in tabs.nth(1).locator("tr").all_inner_texts()]
        self.assertEqual([r.replace(" ", "") for r in rows], ["100", "0cosθ-sinθ", "0sinθcosθ"])
        self.assertEqual(norm(tabs.nth(0).inner_text()).replace(" ", ""), "uvw")
        self.assertEqual(norm(tabs.nth(2).inner_text()).replace(" ", ""), "xyz")
        # 軸の名前
        self.assertEqual(sorted(t for t in self.svg_text("#stage") if t in ("x", "y", "z")), ["x", "y", "z"])

    def test_numbers_at_many_angles(self):
        for deg in (0, 1, 30, 45, 60, 90, 120, 137, 179, 180):
            self.set_range("#th", deg)
            with self.subTest(deg=deg):
                self.assertEqual(self.text("#thlab"), f"{deg}°")
                self.assertEqual(self.text("#th3"), f"{deg}°")
                c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
                rows = [nums(r) for r in self.page.locator("#mat tr").all_inner_texts()]
                # 小数 2 桁の表示：丸めの幅 0.005 に少し足して 0.006
                self.assertClose(rows[0], [1, 0, 0], 0.006, "行列の 1 行目")
                self.assertClose(rows[1], [0, c, -s], 0.006, "行列の 2 行目")
                self.assertClose(rows[2], [0, s, c], 0.006, "行列の 3 行目")
                q = self.shown_q()
                self.assertClose(q, want_q(deg), 0.006, "Q(u, v, w)")
                self.assertEqual(q[0], float(P[0]), "u = x でない")
                # −0.00 と出さない（0 は 0.00）
                self.assertNotIn("-0.00", norm(self.text("#uvw")) + " ".join(norm(r) for r in self.page.locator("#mat tr").all_inner_texts()))

    def test_initial_state_is_90_degrees(self):
        self.assertEqual(self.text("#thlab"), "90°")
        self.assertEqual(self.text("#th3"), "90°")
        self.assertClose(self.shown_q(), want_q(90), 0.006, "最初の Q")
        self.check_drawing(90)

    def test_drawing_matches_axes_at_many_angles(self):
        for deg in (0, 45, 137, 180):
            self.set_range("#th", deg)
            with self.subTest(deg=deg):
                self.check_drawing(deg)

    def test_drawing_after_rotating_the_view_and_reset(self):
        F0 = self.frame()
        self.set_range("#th", 120)
        a = self.svg_to_page("#stage", 180, 160)
        self.drag(a, (a[0] - 70, a[1] + 35))
        F1 = self.frame()
        self.assertGreater(math.hypot(F1[1][0] - F0[1][0], F1[1][1] - F0[1][1]), 3, "視点が回っていない")
        self.check_drawing(120)
        self.click("#reset")
        F2 = self.frame()
        for u, v in zip(F0[1:], F2[1:]):
            self.assertClose(u, v, 0.05, "視点をもどしたあとの軸")
        self.check_drawing(120)


if __name__ == "__main__":
    unittest.main()
