"""S06-1「(1, 2, 3) はどこへ行く矢印か」：教科書の例の空間ベクトル a = (1, 2, 3)。立体の図で、原点から x 方向に 1、
y 方向に 2、z 方向に 3 と進むと矢印の先 P に着くこと、‖a‖ = √14 を見せる。

期待する値は a = (1, 2, 3) から Python で計算する。図の投影の式は使わない：描いてある座標軸・目盛の点から
「画面の上での 1 目盛ぶんの矢印」e_x, e_y, e_z を読み、矢印の先や階段の線を O + (成分)×e の形で比べる
（投影は 1 次なので、どの視点でも成り立つ。縮尺によらない）。

検査していないこと
- 右手系かどうかは、平面の絵だけからは決まらない（奥行きを裏返した絵と区別できない）。この図は床（xy 平面）を
  上から見下ろす視点に限っているので、「z が画面の上向き、x から y へ回る向きが反時計回り」を右手系の条件として確かめる。
- 投影が直交投影（どの軸も同じ縮尺を傾けただけ）かどうか。斜めの投影図でも数学としては誤りではないので、条件にしない。
- 伸びていく途中（アニメーションの間）の線。止まったあとの状態だけを見る。
- 線どうしの前後の重なり、ラベルの置き場所・文字の大きさ・色。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

VEC = (1, 2, 3)  # 教科書の例：a = (1, 2, 3)
AXES = ("x", "y", "z")
NORM_SQ = sum(c * c for c in VEC)  # ‖a‖² = 1² + 2² + 3²

DARK, BLUE, RED, GRID = "#111", "#1240c4", "#b4231f", "#c9c9c9"  # 要素を選ぶのに使う色

MUTATIONS = [
    ("矢印の先の点を変える", "var P=[1,2,3];", "var P=[2,1,3];"),
    ("2 段目の移動量を変える", "[[1,0,0],[1,2,0]]", "[[1,0,0],[1,3,0]]"),
    ("段の数字のラベルを入れ替える", 'var segLab=["1","2","3"];', 'var segLab=["1","3","2"];'),
    ("段の説明の数を変える", "<i>z</i> 方向に 3", "<i>z</i> 方向に 4"),
    ("大きさの表示を変える", "‖ = √14", "‖ = √13"),
    ("成分の表示を変える", "<b>a</b> = (1, 2, 3)", "<b>a</b> = (1, 2, 4)"),
    ("点 P のラベルを変える", 'label("P(1, 2, 3)"', 'label("P(1, 3, 2)"'),
    ("軸の名前を入れ替える", 'var names=["x","y","z"];', 'var names=["y","x","z"];'),
    ("左右を裏返す（左手系の絵になる）", "var sx=p[0]*(-st)+p[1]*ct;", "var sx=p[0]*st-p[1]*ct;"),
    ("最初の視点を変える（x が手前でなくなる）", "var az=35*Math.PI/180", "var az=125*Math.PI/180"),
    ("目盛の点の位置を変える", "u[j]=k; var q=pr(u);", "u[j]=k*1.25; var q=pr(u);"),
    ("目盛の数字を 1 つずらす", "label(String(k2),", "label(String(k2+1),"),
]

TOL = 0.5  # px。座標は丸めずに書いてあるので誤差はほぼ 0。1 目盛は使う視点で 8 px 以上あり、0.5 px は 1/16 目盛より小さい


def sub(p, q):
    return (p[0] - q[0], p[1] - q[1])


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def dot(u, v):
    return u[0] * v[0] + u[1] * v[1]


def dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def comb(o, e, coef):
    """O + Σ coef_j e_j（画面の上の点）。"""
    return (o[0] + sum(c * e[a][0] for c, a in zip(coef, AXES)), o[1] + sum(c * e[a][1] for c, a in zip(coef, AXES)))


class S06(FigureCase):
    FID = "S06-1"

    # ---- 図を読む（座標は数学の向き：上が正）----
    def pts(self, selector: str, kx: str = "cx", ky: str = "cy") -> list[tuple[float, float]]:
        return [(d[kx], -d[ky]) for d in self.attrs(selector, [kx, ky])]

    def segs(self, stroke: str) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        return [((d["x1"], -d["y1"]), (d["x2"], -d["y2"])) for d in self.attrs(f'#sv line[stroke="{stroke}"]', ["x1", "y1", "x2", "y2"])]

    def tips(self, fill: str, origin) -> list[tuple[float, float]]:
        """矢じり（三角形）の頂点のうち、原点から最も遠い点 = 矢印の先。"""
        out = []
        for d in self.attrs(f'#sv polygon[fill="{fill}"]', ["points"]):
            v = nums(d["points"])
            cand = [(v[i], -v[i + 1]) for i in range(0, len(v), 2)]
            out.append(max(cand, key=lambda p: dist(p, origin)))
        return out

    def labels(self) -> list[dict]:
        """SVG の文字と、その中心（数学の向き）。"""
        js = """els => els.map(t => { const b = t.getBBox(); return {s: t.textContent, fill: t.getAttribute('fill'),
                                      x: b.x + b.width / 2, y: -(b.y + b.height / 2)}; })"""
        return [{**d, "s": norm(d["s"])} for d in self.page.locator("#sv text").evaluate_all(js)]

    def frame(self):
        """描いてある座標軸から：原点 O、軸の名前 → 1 目盛ぶんの矢印 e、軸の名前 → 目盛の点 4 つ。"""
        axis_lines = self.segs(DARK)
        self.assertEqual(len(axis_lines), 3, "座標軸が 3 本でない")
        o = axis_lines[0][0]
        for a, _ in axis_lines:
            self.assertLess(dist(a, o), 0.01, "座標軸が 1 点（原点）から出ていない")
        tips = self.tips(DARK, o)
        self.assertEqual(len(tips), 3)
        # 軸の名前：それぞれの矢印の先に最も近い x, y, z
        names = [l for l in self.labels() if l["s"] in AXES]
        self.assertEqual(sorted(l["s"] for l in names), list(AXES), "軸の名前が x, y, z の 1 つずつでない")
        tip_of = {}
        for l in names:
            tip_of[l["s"]] = min(tips, key=lambda t: dist(t, (l["x"], l["y"])))
        self.assertEqual(len(set(tip_of.values())), 3, "軸の名前が、別々の軸に付いていない")
        # 目盛の点：軸の上（原点から矢印の先の向き）にある点を、原点に近い順に
        dots = self.pts(f'#sv circle[r="2"][fill="{DARK}"]')
        self.assertEqual(len(dots), 12, "目盛の点が 3 軸 × 4 個でない")
        e, ticks, used = {}, {}, []
        for a in AXES:
            d = sub(tip_of[a], o)
            on = sorted((p for p in dots if abs(cross(sub(p, o), d)) / math.hypot(*d) < TOL and dot(sub(p, o), d) > 0),
                        key=lambda p: dist(p, o))
            self.assertEqual(len(on), 4, f"{a} 軸の上の目盛の点が 4 個でない（軸どうしが重なる視点ではテストできない）")
            e[a] = sub(on[0], o)
            self.assertGreater(math.hypot(*e[a]), 8, "1 目盛が短すぎる視点")
            for k, p in enumerate(on, 1):  # 目盛は等間隔：k 番目の点 = O + k e
                self.assertLess(dist(p, (o[0] + k * e[a][0], o[1] + k * e[a][1])), TOL, f"{a} 軸の目盛が等間隔でない")
            self.assertGreater(dot(sub(tip_of[a], o), e[a]), 4 * dot(e[a], e[a]), f"{a} 軸の矢印が目盛 4 まで届いていない")
            ticks[a] = on
            used += on
        self.assertEqual(len(set(used)), 12, "目盛の点が 2 つの軸に数えられた（軸どうしが重なる視点）")
        return o, e, ticks

    def assert_arrow_goes_to_p(self, o, e):
        """青の矢印が O から O + 1 e_x + 2 e_y + 3 e_z へ。"""
        blue = self.segs(BLUE)
        self.assertEqual(len(blue), 1, "青の矢印が 1 本でない")
        self.assertLess(dist(blue[0][0], o), TOL, "矢印 a が原点から出ていない")
        tip = self.tips(BLUE, o)
        self.assertEqual(len(tip), 1)
        want = comb(o, e, VEC)
        self.assertLess(dist(tip[0], want), TOL, f"矢印 a の先が (1, 2, 3) の位置でない：描いた点 {tip[0]} / 目盛から {want}")
        # 軸の線（矢じりの手前まで）も、同じ直線の上
        self.assertLess(abs(cross(sub(blue[0][1], o), sub(want, o))) / dist(want, o), TOL)
        return tip[0]

    def assert_stairs(self, o, e, n: int):
        """赤の点線の階段：n 段ぶん。i 段目は i 番目の軸に平行で、長さは成分 VEC[i] 目盛。前の段の終点から始まる。"""
        red = self.segs(RED)
        self.assertEqual(len(red), n, f"{n} 段すすめたのに、赤い線が {len(red)} 本")
        at = o
        for i, (a, b) in enumerate(red):
            coef = [VEC[j] if j == i else 0 for j in range(3)]
            want = (at[0] + VEC[i] * e[AXES[i]][0], at[1] + VEC[i] * e[AXES[i]][1])
            self.assertLess(dist(a, at), TOL, f"{i + 1} 段目が、前の段の終点から始まっていない")
            self.assertLess(dist(b, want), TOL, f"{i + 1} 段目が {AXES[i]} 方向に {VEC[i]} でない（{coef}）")
            at = want
        # 段の終点の赤い点
        ends = self.pts(f'#sv circle[fill="{RED}"]')
        self.assertEqual(len(ends), n)
        for (_, b), p in zip(red, ends):
            self.assertLess(dist(b, p), TOL)
        return at

    def advance(self, times: int = 1):
        for _ in range(times):
            self.click("#btn", wait_ms=800)  # 伸びるアニメーション（約 0.5 秒）が終わるのを待つ

    def step_pairs(self) -> list[tuple[str, int]]:
        return [(a, int(k)) for a, k in re.findall(r"([xyz]) 方向に (\d+)", self.text("#steps"))]

    def red_labels(self) -> list[str]:
        return sorted(l["s"] for l in self.labels() if l["fill"] == RED)

    # ---- テスト ----
    def test_textbook_values(self):
        # ‖a‖ = √(1² + 2² + 3²) = √14。14 は平方数の約数を持たないので、√14 のままが正しい形
        self.assertEqual(NORM_SQ, 14)
        self.assertEqual(sp.sqrt(NORM_SQ), sp.sqrt(sp.Matrix(VEC).dot(sp.Matrix(VEC))))
        self.assertEqual(sp.sqrt(NORM_SQ).as_coeff_Mul()[0], 1)

    def test_static_text(self):
        self.assertEqual(nums(self.text("h1")), list(VEC), "題の成分")
        vals = self.text(".vals")
        comp, size = vals.split("‖", 1)
        self.assertRegex(comp, r"^a = \(")
        self.assertEqual(nums(comp), list(VEC), "a の成分の表示")
        m = re.search(r"‖a‖ = √(\d+)$", "‖" + size)
        self.assertIsNotNone(m, f"大きさの表示が読めない: {vals!r}")
        self.assertEqual(int(m.group(1)), NORM_SQ, "‖a‖ の根号の中")
        # 見るポイント：x → y → z の順
        pt = self.text(".pt")
        self.assertEqual(re.findall(r"[xyz]", pt), list(AXES))
        # 点 P のラベル（図の中）
        p_labels = [l["s"] for l in self.labels() if l["s"].startswith("P")]
        self.assertEqual(len(p_labels), 1)
        self.assertEqual(nums(p_labels[0]), list(VEC), "P の座標のラベル")
        self.assertEqual(self.text("#steps"), "")
        self.assertEqual(self.red_labels(), [])
        self.assertEqual(self.segs(RED), [], "最初から階段が出ている")

    def test_initial_view_is_x_front_y_right_z_up(self):
        o, e, _ = self.frame()
        ex, ey, ez = e["x"], e["y"], e["z"]
        self.assertGreater(ez[1], 0, "z 軸が上向きでない")
        self.assertLess(abs(ez[0]), 0.05 * ez[1], "z 軸が画面のまっすぐ上でない")
        self.assertGreater(ey[0], abs(ey[1]), "y 軸が右向きでない")
        self.assertLess(ex[1], 0, "x 軸が手前（画面の下の側）に向いていない")
        self.assertGreater(cross(ex, ey), 0, "x から y へ回る向きが反時計回りでない（上から見て右手系でない）")

    def test_arrow_tip_is_at_1_2_3_on_the_drawn_scale(self):
        o, e, _ = self.frame()
        self.assert_arrow_goes_to_p(o, e)

    def test_tick_numbers_name_the_right_ticks(self):
        _, _, ticks = self.frame()
        idx = {p: k for a in AXES for k, p in enumerate(ticks[a], 1)}
        shown = [l for l in self.labels() if l["fill"] == DARK and re.fullmatch(r"\d+", l["s"])]
        # 置き場所が無い数字は出さない作りなので、出ている数字だけを見る。ただし最初の視点で半分以上は出ていること
        self.assertGreaterEqual(len(shown), 6, "目盛の数字がほとんど出ていない")
        for l in shown:
            near = min(idx, key=lambda p: dist(p, (l["x"], l["y"])))
            self.assertEqual(int(l["s"]), idx[near], f"目盛の数字 {l['s']} が、原点から {idx[near]} 番目の目盛の点のそばにある")
        # a の成分 1, 2, 3 を読むのに要る数字が、どれも出ている
        self.assertLessEqual({1, 2, 3}, {int(l["s"]) for l in shown})

    def test_grid_is_on_the_xy_plane_at_whole_numbers(self):
        o, e, _ = self.frame()
        ex, ey = e["x"], e["y"]
        det = cross(ex, ey)
        grid = self.segs(GRID)
        self.assertGreaterEqual(len(grid), 4)
        for a, b in grid:
            coords = []
            for p in (a, b):
                d = sub(p, o)
                s, t = cross(d, ey) / det, cross(ex, d) / det  # p = O + s e_x + t e_y
                self.assertLess(abs(s - round(s)) + abs(t - round(t)), 0.03, "方眼の線の端が、整数の点でない")
                coords.append((round(s), round(t)))
            self.assertTrue(coords[0][0] == coords[1][0] or coords[0][1] == coords[1][1], "方眼の線が x 軸にも y 軸にも平行でない")
        # P の真下の点 (1, 2, 0) を通る線が、両方の向きにある
        xs = {c for (a, b) in grid for c in [round(cross(sub(a, o), ey) / det)] if abs(cross(sub(b, o), ey) / det - c) < 0.03}
        ys = {c for (a, b) in grid for c in [round(cross(ex, sub(a, o)) / det)] if abs(cross(ex, sub(b, o)) / det - c) < 0.03}
        self.assertIn(VEC[0], xs)
        self.assertIn(VEC[1], ys)

    def test_steps_go_x1_y2_z3_and_end_at_the_arrow_tip(self):
        o, e, _ = self.frame()
        tip = self.assert_arrow_goes_to_p(o, e)
        want_pairs = list(zip(AXES, VEC))
        seen = []
        for n in (1, 2, 3):
            self.advance()
            with self.subTest(step=n):
                end = self.assert_stairs(o, e, n)
                self.assertEqual(self.step_pairs(), want_pairs[:n], "段の説明（向きと数）")
                # 新しく出た赤い数字が、その段の移動量（＝ a の n 番目の成分）
                now = self.red_labels()
                new = list(now)
                for s in seen:
                    new.remove(s)
                self.assertEqual(new, [str(VEC[n - 1])], f"{n} 段目に付いた数字")
                seen = now
                ring = self.attrs(f'#sv circle[fill="none"][stroke="{RED}"]', ["cx", "cy"])
                if n < 3:
                    self.assertGreater(dist(end, tip), 8, "途中の段で、もう矢印の先に着いている")
                    self.assertEqual(ring, [], "着く前に、到着の印が出ている")
                    self.assertNotIn("着く", self.text("#steps"))
                else:
                    self.assertLess(dist(end, tip), TOL, "3 段目の終点が矢印の先と一致しない")
                    self.assertEqual(len(ring), 1, "到着の印が無い")
                    self.assertLess(dist((ring[0]["cx"], -ring[0]["cy"]), tip), TOL)
                    self.assertRegex(self.text("#steps"), r"P に着く$")
        # 4 回目で最初にもどる
        self.advance()
        self.assertEqual(self.segs(RED), [])
        self.assertEqual(self.text("#steps"), "")
        self.assertEqual(self.red_labels(), [])
        self.assert_arrow_goes_to_p(o, e)

    def test_everything_still_holds_after_rotating_the_view(self):
        self.advance(3)
        o0, e0, _ = self.frame()
        box = self.page.locator("#sv").bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        prev = e0
        for move in ((70, -25), (-110, 40), (45, 60), (-60, -90)):
            self.drag((cx, cy), (cx + move[0], cy + move[1]))
            with self.subTest(move=move):
                o, e, _ = self.frame()
                self.assertGreater(max(dist(e[a], prev[a]) for a in AXES), 1.0, "ドラッグしても視点が変わらない")
                tip = self.assert_arrow_goes_to_p(o, e)
                end = self.assert_stairs(o, e, 3)
                self.assertLess(dist(end, tip), TOL)
                # 回しても右手系のまま（床を上から見ている：z が上、x → y が反時計回り）
                self.assertGreater(e["z"][1], 0)
                self.assertGreater(cross(e["x"], e["y"]), 0)
                self.assertEqual(self.step_pairs(), list(zip(AXES, VEC)))
                prev = e


if __name__ == "__main__":
    unittest.main()
