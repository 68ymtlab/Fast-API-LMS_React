"""S30-1「掛け算は回転と拡大」：本文の例 z1 = 1 + i（|z1| = √2、arg z1 = π/4）に、ドラッグした z2 を掛けた z1z2。
期待する値は、z1 = 1 + i と、テストでドラッグした先の z2（極形式）から Python で計算する。

検査していないこと：
- 「回転の円弧と伸びの点線で、π/4 回転して √2 倍と見せる」ことの見え方（分かりやすさ）は機械では決められない。
  描いた円弧の始点・中点・終点と、点線の両端の位置（積の向きに |z2| から |z1z2| まで）は確かめる。
- ラベルが点や線と重ならないこと（置き場所の選び方）はレイアウトなので検査しない。
"""
from __future__ import annotations

import cmath
import math
import re
import unittest
from fractions import Fraction

import sympy as sp

from harness import FigureCase, norm

Z1 = 1 + 1j  # 本文の例 z1 = 1 + i
GREEN, RED, BLUE = "#0a7a3d", "#c01c1c", "#1340c0"  # 要素を選ぶためだけに使う（z2・積・z1）

MUTATIONS = [
    ("積の実部の式を変える", "var px=z1.x*x2 - z1.y*y2", "var px=z1.x*x2 + z1.y*y2"),
    ("z1 を変える", "var z1={x:1,y:1}", "var z1={x:1,y:2}"),
    ("画面の |z1| の表示を変える", "|z<sub>1</sub>| = √2，", "|z<sub>1</sub>| = 2，"),
    ("回した点（円弧の終点）の角度を変える", "thE=th2+Math.PI/4", "thE=th2+Math.PI/3"),
    ("円弧の回る向きを逆にする", "' 0 0 0 '+bx+' '+by", "' 0 0 1 '+bx+' '+by"),
    ("偏角の等式の右辺の表示を変える", '" = π/4 + "+(z2.a<0', '" = π/3 + "+(z2.a<0'),
    ("絶対値の等式の左辺を変える", 'fmt(r3)+" = √2 × "', 'fmt(r3*r3)+" = √2 × "'),
    ("積の矢印を別の位置に描く", "arrowLine(OX,OY,X(px),Y(py),RD,2.4)", "arrowLine(OX,OY,X(py),Y(px),RD,2.4)"),
    ("伸びのラベルを変える", "'√2 倍'", "'2 倍'"),
]

_CX = re.compile(r"^(-?\d+\.\d+) ([+-]) (\d+\.\d+)i$")
_PI = re.compile(r"^\(?(-?)(\d*)π(?:/(\d+))?\)?$")


def parse_complex(s: str) -> complex:
    """「2.00 - 1.50i」→ complex。"""
    m = _CX.match(norm(s))
    if not m:
        raise ValueError(f"複素数が読めない: {s!r}")
    return complex(float(m.group(1)), float(m.group(3)) * (-1 if m.group(2) == "-" else 1))


def parse_pi(s: str) -> Fraction:
    """「−3π/4」「(−π/2)」「π」「0」→ π の何倍か。"""
    s = norm(s)
    if s in ("0", "(0)"):
        return Fraction(0)
    m = _PI.match(s)
    if not m:
        raise ValueError(f"π の分数が読めない: {s!r}")
    n = Fraction(int(m.group(2) or 1), int(m.group(3) or 1))
    return -n if m.group(1) else n


def ang_diff(a: float, b: float) -> float:
    """2 つの角（ラジアン）の差を、2π の差を除いて（0〜π）。"""
    d = (a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


class S30(FigureCase):
    FID = "S30-1"

    # ---- 読む ----
    def frame(self):
        """原点（実軸と虚軸の交点）と、方眼 1 目盛の長さ（viewBox の単位）。"""
        axes = self.attrs("#fig > line", ["x1", "y1", "x2", "y2"])
        oy = [a["y1"] for a in axes if a["y1"] == a["y2"]][0]
        ox = [a["x1"] for a in axes if a["x1"] == a["x2"]][0]
        xs = sorted({g["x1"] for g in self.attrs("#grid line", ["x1", "x2"]) if g["x1"] == g["x2"]})
        unit = (xs[-1] - xs[0]) / (len(xs) - 1)
        return ox, oy, unit

    def pt(self, sel: str, ox: float, oy: float) -> complex:
        """円の中心を、原点から見た向き（数学の向き：上が正）の複素数に。viewBox の単位のまま。"""
        c = self.attrs(sel, ["cx", "cy"])
        self.assertEqual(len(c), 1, sel)
        return complex(c[0]["cx"] - ox, -(c[0]["cy"] - oy))

    def shown(self):
        """画面の z2・z1z2、絶対値の等式の 3 つの数、偏角の等式の π の分数（左辺・右辺・注の 2 つ）。"""
        z2 = parse_complex(self.text("#vz2").split("=", 1)[1])
        pr = parse_complex(self.text("#vpr").split("=", 1)[1])
        m = re.match(r"^(\S+) = √2 × (\S+)$", self.text("#vabs .num"))
        self.assertIsNotNone(m, self.text("#vabs .num"))
        r3, r2 = float(m.group(1)), float(m.group(2))
        nums_ = [norm(s) for s in self.page.locator("#varg .num").all_inner_texts()]
        self.assertEqual(len(nums_), 1)
        lhs, rhs = nums_[0].split(" = ")
        self.assertTrue(rhs.startswith("π/4 + "), f"右辺が π/4 + … でない: {rhs!r}")
        note = self.page.locator("#varg .note").all_inner_texts()
        note_pair = None
        if note:
            m = re.match(r"^（(\S+) と (\S+) は同じ向き）$", norm(note[0]))
            self.assertIsNotNone(m, note[0])
            note_pair = (parse_pi(m.group(1)), parse_pi(m.group(2)))
        return z2, pr, r3, r2, parse_pi(lhs), parse_pi(rhs[len("π/4 + "):]), note_pair

    # ---- 動かす ----
    def drag_z2_to(self, r: float, deg: float) -> None:
        """緑の点 z2 を、極形式 r(cos deg + i sin deg) の位置へドラッグする（位置は描いた方眼から決める）。"""
        ox, oy, unit = self.frame()
        c = self.attrs(f'#dyn circle[fill="{GREEN}"]', ["cx", "cy"])[0]
        tx, ty = ox + unit * r * math.cos(math.radians(deg)), oy - unit * r * math.sin(math.radians(deg))
        self.drag(self.svg_to_page("#fig", c["cx"], c["cy"]), self.svg_to_page("#fig", tx, ty))

    # ---- 確かめる（1 つの状態） ----
    def check_state(self, want_z2: complex):
        z2, pr, r3, r2, lhs, rhs, note = self.shown()
        want_pr = Z1 * want_z2
        # z2 の表示：小数 2 桁の丸めで 0.005、ドラッグ先は丸めの無い値なので 0.006
        self.assertClose([z2.real, z2.imag], [want_z2.real, want_z2.imag], 0.006, "z2 の表示")
        # 積の表示：z1z2 を計算した値と（丸め 0.005 → 0.006）
        self.assertClose([pr.real, pr.imag], [want_pr.real, want_pr.imag], 0.006, "z1z2 の表示")
        # 表示どうしでも：画面の z2 に (1+i) を掛けたもの（z2 の丸め 2×0.005 と積の丸め 0.005 → 0.016）
        sp_pr = Z1 * z2
        self.assertClose([pr.real, pr.imag], [sp_pr.real, sp_pr.imag], 0.016, "画面の z2 × (1+i)")
        # |z1z2| = |z1||z2|：右辺の |z2| は小数 2 桁（丸め 0.005）、左辺 |z1z2| も（0.005）→ 0.006
        self.assertClose(r2, abs(want_z2), 0.006, "|z2|")
        self.assertClose(r3, abs(want_pr), 0.006, "|z1z2|")
        self.assertClose(r3, math.sqrt(2) * r2, 0.006 + math.sqrt(2) * 0.005, "|z1z2| = √2 × |z2| の表示")
        # 偏角：表示は π の分数なのでぴったり。左辺 = π/4 + 右辺
        self.assertEqual(lhs, Fraction(1, 4) + rhs, "arg(z1z2) = π/4 + arg z2 の表示")
        # 右辺が z2 の偏角、左辺が積の偏角（2π の差を除いて）。ドラッグ先が 15° 刻みなので 0.01 rad で十分
        self.assertLess(ang_diff(float(rhs) * math.pi, cmath.phase(want_z2)), 0.01, "arg z2 の表示")
        self.assertLess(ang_diff(float(lhs) * math.pi, cmath.phase(want_pr)), 0.01, "arg(z1z2) の表示")
        self.assertTrue(-1 < rhs <= 1, f"arg z2 は -π より大きく π 以下で表示: {rhs}")
        if note is None:
            self.assertTrue(-1 < lhs <= 1, f"注なしの左辺は -π〜π の範囲のはず: {lhs}")
        else:
            # 注：左辺と、-π〜π に直した積の偏角が「同じ向き」= 2π の整数倍の差
            self.assertEqual(note[0], lhs)
            self.assertNotEqual(note[0], note[1])
            self.assertEqual((note[0] - note[1]) % 2, 0, "注の 2 つの角が 2π の倍数の差でない")
            self.assertTrue(-1 < note[1] <= 1)
            self.assertLess(ang_diff(float(note[1]) * math.pi, cmath.phase(want_pr)), 0.01)
        self.check_drawing(want_z2)

    def check_drawing(self, want_z2: complex):
        """描いた点・矢印・円弧・点線。縮尺は方眼から読み、比も縮尺によらない形で確かめる。"""
        ox, oy, unit = self.frame()
        u = self.pt(f'#dyn circle[fill="{BLUE}"]', ox, oy)   # z1 の点
        v = self.pt(f'#dyn circle[fill="{GREEN}"]', ox, oy)  # z2 の点
        w = self.pt(f'#dyn circle[fill="{RED}"]', ox, oy)    # 積の点
        rot = self.pt('#dyn circle[fill="#fff"]', ox, oy)    # z2 を π/4 回した点
        # 座標は方眼の単位で、z1 = 1 + i、z2・積は計算した位置（描画は丸めない値：0.02 目盛まで）
        self.assertClose([u.real / unit, u.imag / unit], [1, 1], 0.02, "z1 の点")
        self.assertClose([v.real / unit, v.imag / unit], [want_z2.real, want_z2.imag], 0.02, "z2 の点")
        wp = Z1 * want_z2
        self.assertClose([w.real / unit, w.imag / unit], [wp.real, wp.imag], 0.02, "z1z2 の点")
        # 縮尺によらない形：描いた積の点 ÷ 描いた z2 の点 = 1 + i
        q = w / v
        self.assertClose([q.real, q.imag], [1, 1], 0.01, "描いた z1z2 ÷ 描いた z2")
        # 回した点 × √2 = 積の点（π/4 回して √2 倍）
        self.assertClose([rot.real * math.sqrt(2), rot.imag * math.sqrt(2)], [w.real, w.imag], 0.5, "回した点 × √2")
        # z1 の線：原点から z1 の点まで
        bl = [l for l in self.lines("#dyn line") if l["stroke"] == BLUE]
        self.assertEqual(len(bl), 1)
        self.assertClose([bl[0]["x1"] - ox, bl[0]["y1"] - oy, bl[0]["dx"], bl[0]["dy"]], [0, 0, u.real, u.imag], 0.5, "z1 の線")
        # z2 の線（緑の破線）：原点から z2 の点まで
        gl = [l for l in self.lines("#dyn line") if l["stroke"] == GREEN]
        self.assertEqual(len(gl), 1)
        self.assertClose([gl[0]["x1"] - ox, gl[0]["y1"] - oy, gl[0]["dx"], gl[0]["dy"]], [0, 0, v.real, v.imag], 0.5, "z2 の線")
        # 積の矢印：原点から積の向きに伸び、矢じりの先が積の点
        reds = self.lines("#dyn line")
        pl = [l for l in reds if l["stroke"] == RED and l["stroke-dasharray"] is None and abs(l["x1"] - ox) < 0.01 and abs(l["y1"] - oy) < 0.01]
        self.assertEqual(len(pl), 1, "原点から出る赤い矢印が 1 本でない")
        d = complex(pl[0]["dx"], pl[0]["dy"])
        self.assertLess(abs((d / w).imag), 0.01, "積の矢印の向きが積の点と違う")
        # 線は矢じりの手前で切ってある（矢じりの長さは積が短いほど線に対して大きい）ので、線の長さの割合は決めない。
        # 確かめるのは：積の点と同じ向き（逆向きでない）で、積の点を越えないこと。先が積の点にあることは、次の矢じりの先で確かめる
        self.assertGreater((d / w).real, 0, "積の矢印が積の点と逆向き")
        self.assertLessEqual((d / w).real, 1.001, "積の矢印の線が積の点を越えている")
        tips = [self.poly_tip(p) for p in self.attrs(f'#dyn polygon[fill="{RED}"]', ["points"])]
        self.assertTrue(any(abs(t - w) < 0.5 for t in [complex(x - ox, -(y - oy)) for x, y in tips]), "積の点に矢じりの先が無い")
        # 回転の円弧：z2 の点から、半径 |z2| のまま反時計回りに π/4 回って、回した点へ（中点は arg z2 + π/8）
        path = self.page.locator("#dyn path").first
        start, mid, end = path.evaluate(
            """p => { const L = p.getTotalLength(); return [0, L/2, L].map(t => { const q = p.getPointAtLength(t); return [q.x, q.y]; }); }""")
        to_c = lambda xy: complex(xy[0] - ox, -(xy[1] - oy))
        want_mid = v * cmath.exp(1j * math.pi / 8)
        self.assertClose([to_c(start).real, to_c(start).imag], [v.real, v.imag], 0.5, "円弧の始点 = z2")
        self.assertClose([to_c(end).real, to_c(end).imag], [rot.real, rot.imag], 0.5, "円弧の終点 = 回した点")
        self.assertClose([to_c(mid).real, to_c(mid).imag], [want_mid.real, want_mid.imag], 0.5, "円弧の中点（反時計回りに π/8）")
        # √2 倍の点線：積の向きに、原点から |z2| のところから |z1z2| のところまで（横にずらしてあるので、積の向きへの射影で比べる）
        dl = [l for l in reds if l["stroke"] == RED and l["stroke-dasharray"] == "3 3"]
        self.assertEqual(len(dl), 1)
        s0 = complex(dl[0]["x1"] - ox, -(dl[0]["y1"] - oy))
        dirw = w / abs(w)
        tip = min((complex(x - ox, -(y - oy)) for x, y in tips), key=lambda t: abs(t - (s0 + dirw * (abs(w) - abs(v)))))
        self.assertClose((s0 / dirw).real, abs(v), 0.5, "点線の始まり = |z2|")
        self.assertClose((tip / dirw).real, abs(w), 0.5, "点線の先 = |z1z2|")
        self.assertAlmostEqual((s0 / dirw).imag, (tip / dirw).imag, delta=0.5, msg="点線が積の向きと平行でない")

    @staticmethod
    def poly_tip(p) -> tuple[float, float]:
        """矢じり（三角形）の先 = points の最初の点。"""
        x, y = str(p["points"]).split()[0].split(",")
        return float(x), float(y)

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う z1 = 1 + i の絶対値・偏角を確かめる
        z = 1 + sp.I
        self.assertEqual(sp.Abs(z), sp.sqrt(2))
        self.assertEqual(sp.arg(z), sp.pi / 4)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("掛け算は回転と拡大", body)
        self.assertIn("見るポイント：掛けると偏角は足し算、絶対値は掛け算になる", body)
        self.assertIn("z1 = 1 + i |z1| = √2，arg z1 = π/4（45°）", body)
        self.assertIn("|z1z2| = |z1||z2|", self.text("#vabs"))
        self.assertIn("arg(z1z2) = arg z1 + arg z2", self.text("#varg"))
        labels = self.svg_text("#fig")
        for lab in ("実軸", "虚軸", "z1", "z2", "z1z2", "√2 倍", "π/4 回転"):
            self.assertIn(lab, labels)

    def test_tick_labels_are_at_the_right_places(self):
        ox, oy, unit = self.frame()
        ts = self.attrs("#ticks text", ["x", "y"])
        txt = [norm(t) for t in self.page.locator("#ticks text").all_text_contents()]
        for t, a in zip(txt, ts):
            with self.subTest(t=t):
                if t.endswith("i"):  # 虚軸の目盛：高さが ±2 目盛
                    self.assertAlmostEqual(-(a["y"] - 5 - oy) / unit, float(t[:-1] or 1), delta=0.2)
                else:  # 実軸の目盛
                    self.assertAlmostEqual((a["x"] - ox) / unit, float(t), delta=0.01)

    def test_initial_state(self):
        # 最初は z2 = 2 + 0i → z1z2 = 2 + 2i、|z1z2| = 2√2、arg = π/4
        z2, pr, r3, r2, lhs, rhs, note = self.shown()
        self.assertEqual(self.text("#vz2"), "z2 = 2.00 + 0.00i")
        self.assertEqual(self.text("#vpr"), "z1z2 = 2.00 + 2.00i")
        self.assertEqual(self.text("#vabs .num"), "2.83 = √2 × 2.00")
        self.assertEqual((lhs, rhs, note), (Fraction(1, 4), Fraction(0), None))
        self.check_state(2 + 0j)

    def test_drag_to_many_positions(self):
        # 途中の数点・負の偏角・偏角の和が π を超える所（注が出る）
        for r, deg in ((1.5, 120), (2.0, -90), (1.2, -165), (2.5, 150), (1.8, -45), (1.0, 180), (2.2, 60), (0.7, 255)):
            self.drag_z2_to(r, deg)
            with self.subTest(r=r, deg=deg):
                self.check_state(cmath.rect(r, math.radians(deg)))

    def test_note_when_the_sum_passes_pi(self):
        # z2 の偏角 = 5π/6 → π/4 + 5π/6 = 13π/12、-π〜π では -11π/12（同じ向き）
        self.drag_z2_to(2.5, 150)
        z2, pr, r3, r2, lhs, rhs, note = self.shown()
        self.assertEqual((lhs, rhs), (Fraction(13, 12), Fraction(5, 6)))
        self.assertEqual(note, (Fraction(13, 12), Fraction(-11, 12)))

    def test_ends_of_the_drag_range(self):
        # |z2| の両端（0.5 と 2.8 で止まる）：それより外へ引いても端の値
        for r_drag, r_want, deg in ((0.2, 0.5, 30), (3.6, 2.8, 45), (2.8, 2.8, -135), (0.5, 0.5, 90)):
            self.drag_z2_to(r_drag, deg)
            with self.subTest(r=r_drag, deg=deg):
                self.check_state(cmath.rect(r_want, math.radians(deg)))

    def test_reset_button(self):
        self.drag_z2_to(1.5, -60)
        self.check_state(cmath.rect(1.5, math.radians(-60)))
        self.click("#reset")
        self.assertEqual(self.text("#vz2"), "z2 = 2.00 + 0.00i")
        self.check_state(2 + 0j)


if __name__ == "__main__":
    unittest.main()
