"""S01-1「矢印を動かしても同じベクトル」：計画の例 a = (3, 2)（原点 O から P(3, 2) への矢印）を、始点をずらして平行移動する図。
期待する値は、この成分 (3, 2) と始点の座標から Python で計算する（終点 = 始点 + (3, 2)、|a| = √(3² + 2²)）。

座標は、図が描いた方眼（-6〜6 の 13 本ずつの線）から縮尺と原点を読み、数学の座標になおして比べる（縮尺によらない）。

検査していないこと：
- 「a」の文字・始点 A／終点 B の文字の置き場所（重ならないように動くので、位置は検査しない。文字があることだけ確かめる）。
- 「始点を原点にもどす」の動きの途中（アニメーションの途中のコマ）。動き終わったあとの状態だけ確かめる。
"""
from __future__ import annotations

import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = (3, 2)  # 計画の例の成分（原点 O から P(3, 2)）
LIM = 6  # 座標平面の範囲 -6〜6（計画）

MUTATIONS = [
    ("成分の数を変える", "var A1 = 3, A2 = 2;", "var A1 = 3, A2 = 3;"),
    ("成分の表示を 終点−始点 でなくする", "var d1 = ex - sx, d2 = ey - sy;", "var d1 = ex - sx, d2 = ey + sy;"),
    ("終点を始点といっしょに動かさない", "var ex = sx + A1, ey = sy + A2;", "var ex = A1, ey = sy + A2;"),
    ("大きさの表示を変える", '"√" + Math.round(sq);', '"√" + Math.round(sq + 1);'),
    ("引き算の式の表示の符号を変える", 'num(ex) + "−" + par(sx)', 'num(ex) + "+" + par(sx)'),
    ("原点からの薄い矢印の終点を入れ替える", "drawArrow(g, X(0), Y(0), X(A1), Y(A2),", "drawArrow(g, X(0), Y(0), X(A2), Y(A1),"),
    ("点線の直角の頂点を変える", "var cx = X(ex), cy = Y(sy);", "var cx = X(ex), cy = Y(ey);"),
    ("点 P のラベルの座標を入れ替える", 'ps = "P(" + A1 + ", " + A2 + ")"', 'ps = "P(" + A2 + ", " + A1 + ")"'),
    ("横の点線のラベルの数を変える", "putLabel(gLegs, c3, String(A1),", "putLabel(gLegs, c3, String(A1 + 1),"),
    ("x 軸の目盛の数字を 1 目盛ずらす", "a.appendChild(el(\"text\",{x:X(t),y:Y(-LIM)+19,", "a.appendChild(el(\"text\",{x:X(t+1),y:Y(-LIM)+19,"),
    ("ドラッグで、手の動きの 2 倍動く", "var nx = clamp(Math.round(m.x - offx),", "var nx = clamp(2 * Math.round(m.x - offx),"),
    ("ドラッグで終点が方眼の外へ出られる", "LIM - A1);", "LIM - A1 + 2);"),
]


def snum(v: int) -> str:
    """画面の数の書き方（norm のあと：全角のマイナスは半角）。"""
    return str(v)


def par(v: int) -> str:
    return f"({v})" if v < 0 else str(v)


NORM2 = A[0] ** 2 + A[1] ** 2
NORM_TEXT = str(sp.sqrt(NORM2)) if sp.sqrt(NORM2).is_Integer else f"√{NORM2}"  # 13 は平方数でないので √13


class S01(FigureCase):
    FID = "S01-1"

    # ---- 読む道具 ----
    def frame(self):
        """方眼の線から、原点（viewBox の座標）と 1 目盛の長さ U を読む。軸の線が方眼のまん中にあることも確かめる。"""
        g = self.lines("#grid line")
        vx = sorted(l["x1"] for l in g if abs(l["x1"] - l["x2"]) < 1e-6)
        hy = sorted(l["y1"] for l in g if abs(l["y1"] - l["y2"]) < 1e-6)
        self.assertEqual((len(vx), len(hy)), (2 * LIM + 1, 2 * LIM + 1), "方眼の線の本数（-6〜6）")
        u = (vx[-1] - vx[0]) / (2 * LIM)
        for i, x in enumerate(vx):
            self.assertAlmostEqual(x, vx[0] + i * u, delta=0.01, msg="縦の方眼の間隔")
        for i, y in enumerate(hy):
            self.assertAlmostEqual(y, hy[0] + i * u, delta=0.01, msg="横の方眼の間隔（縦と同じ縮尺）")
        ax = self.lines("#axes line")
        yaxis = [l for l in ax if abs(l["dx"]) < 1e-6][0]
        xaxis = [l for l in ax if abs(l["dy"]) < 1e-6][0]
        ox, oy = yaxis["x1"], xaxis["y1"]
        self.assertAlmostEqual(ox, vx[LIM], delta=0.01, msg="y 軸が方眼のまん中（x = 0）")
        self.assertAlmostEqual(oy, hy[LIM], delta=0.01, msg="x 軸が方眼のまん中（y = 0）")
        return ox, oy, u

    def to_math(self, fr, x, y):
        ox, oy, u = fr
        return ((x - ox) / u, (oy - y) / u)

    def drawn(self):
        """描いた本体の矢印（始点の●・矢じりの先）、原点からの薄い矢印、点線の 2 辺を数学の座標で。"""
        fr = self.frame()
        c = self.attrs("#arrow circle", ["cx", "cy"])[0]
        tip = self.attrs("#arrow polygon", ["points"])[0]["points"].split()[0].split(",")
        g_tip = self.attrs("#ghost polygon", ["points"])[0]["points"].split()[0].split(",")
        g_line = self.lines("#ghost line")[0]
        legs = [(self.to_math(fr, l["x1"], l["y1"]), self.to_math(fr, l["x2"], l["y2"])) for l in self.lines("#legs line")]
        return {
            "start": self.to_math(fr, c["cx"], c["cy"]),
            "end": self.to_math(fr, float(tip[0]), float(tip[1])),
            "ghost": (self.to_math(fr, g_line["x1"], g_line["y1"]), self.to_math(fr, float(g_tip[0]), float(g_tip[1]))),
            "legs": legs,
        }

    def readout(self):
        """画面の 成分・大きさ・始点と終点・引き算の式。"""
        pts = self.text("#pts")
        m = re.fullmatch(r"始点 ([OA])\((-?\d+), (-?\d+)\)\s*終点 ([PB])\((-?\d+), (-?\d+)\)", pts.replace("　", " "))
        self.assertIsNotNone(m, f"始点・終点の表示が読めない: {pts!r}")
        return {
            "comp": self.text("#comp"), "norm": self.text("#norm"), "diff": self.text("#diff"),
            "names": (m.group(1), m.group(4)),
            "start": (int(m.group(2)), int(m.group(3))), "end": (int(m.group(5)), int(m.group(6))),
        }

    def check_state(self, start):
        """始点が start のときに、画面の数と描いた矢印がすべて a = (3, 2) の平行移動になっていること。"""
        want_end = (start[0] + A[0], start[1] + A[1])
        r = self.readout()
        self.assertEqual(r["start"], start, "始点の表示")
        self.assertEqual(r["end"], want_end, "終点 = 始点 + (3, 2)")
        self.assertEqual(r["comp"], f"({A[0]}, {A[1]})", "成分はどこでも (3, 2)")
        self.assertEqual(r["norm"], NORM_TEXT, "大きさはどこでも √13")
        at_o = start == (0, 0)
        self.assertEqual(r["names"], ("O", "P") if at_o else ("A", "B"))
        nm = "OP" if at_o else "AB"
        want_diff = (f"{nm} = 終点 - 始点 = ({snum(want_end[0])}-{par(start[0])}, {snum(want_end[1])}-{par(start[1])})"
                     f" = ({want_end[0] - start[0]}, {want_end[1] - start[1]})")
        self.assertEqual(r["diff"], norm(want_diff), "引き算の式")
        # 描いた矢印：始点の●が表示の始点、矢じりの先が表示の終点（どちらも格子点なので 0.02 目盛まで）
        d = self.drawn()
        self.assertClose(d["start"], start, 0.02, "描いた始点")
        self.assertClose(d["end"], want_end, 0.02, "描いた終点")
        # 終点が座標平面（-6〜6）の中
        for v in want_end + start:
            self.assertLessEqual(abs(v), LIM)
        # 点線の直角 2 辺：始点から x 方向に 3、そこから y 方向に 2（どの位置でも同じ形）
        (h0, h1), (v0, v1) = d["legs"]
        self.assertClose(h0, start, 0.02, "横の点線の始め")
        self.assertClose((h1[0] - h0[0], h1[1] - h0[1]), (A[0], 0), 0.02, "横の点線 = x 方向の移動 3")
        self.assertClose(v0, h1, 0.02, "2 辺がつながっている")
        self.assertClose((v1[0] - v0[0], v1[1] - v0[1]), (0, A[1]), 0.02, "縦の点線 = y 方向の移動 2")
        # 原点からの薄い矢印はいつも O → P(3, 2)
        self.assertClose(d["ghost"][0], (0, 0), 0.02, "薄い矢印の始点 O")
        self.assertClose(d["ghost"][1], A, 0.02, "薄い矢印の終点 P")
        # 点線の数のラベル：横の点線のそばに「3」、縦の点線のそばに「2」
        self.check_leg_labels()
        # 始点 A・終点 B の文字（原点にいるときは O・P なので出さない）
        labels = self.svg_text("#arrow")
        self.assertEqual(("A" in labels, "B" in labels), (not at_o, not at_o))

    def check_leg_labels(self):
        hl, vl = self.lines("#legs line")
        ts = self.attrs("#legs text", ["x", "y"])
        contents = [norm(t) for t in self.page.locator("#legs text").all_text_contents()]
        near_h = [c for c, t in zip(contents, ts)
                  if min(hl["x1"], hl["x2"]) < t["x"] < max(hl["x1"], hl["x2"]) and abs(t["y"] - hl["y1"]) < 25]
        near_v = [c for c, t in zip(contents, ts)
                  if min(vl["y1"], vl["y2"]) - 8 < t["y"] < max(vl["y1"], vl["y2"]) + 8 and abs(t["x"] - vl["x1"]) < 20]
        self.assertIn(str(A[0]), near_h, f"横の点線の数のラベル: {near_h}")
        self.assertNotIn(str(A[1]), [c for c in near_h if c != str(A[0])])
        self.assertIn(str(A[1]), near_v, f"縦の点線の数のラベル: {near_v}")

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う大きさそのものを確かめる：|a| = √(3² + 2²) = √13
        self.assertEqual(sp.sqrt(A[0] ** 2 + A[1] ** 2), sp.sqrt(13))
        self.assertEqual(NORM_TEXT, "√13")

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("矢印を動かしても同じベクトル", body)
        self.assertIn("成分 (a1, a2) は変わらない", body)
        r = self.readout()
        self.assertEqual(r["comp"], "(3, 2)")
        self.assertEqual(r["norm"], "√13")
        self.assertEqual(r["diff"], "OP = 終点 - 始点 = (3-0, 2-0) = (3, 2)")
        labels = self.svg_text("#legs")
        self.assertIn("O", labels)
        self.assertIn("P(3, 2)", labels)
        self.assertIn("a", self.svg_text("#arrow"))

    def test_axes_ticks_are_at_their_values(self):
        ox, oy, u = fr = self.frame()
        ts = self.attrs("#axes text", ["x", "y"])
        cs = [norm(t) for t in self.page.locator("#axes text").all_text_contents()]
        # 下の列 = 方眼の下で、左の列（方眼の左の外）でないもの。左下の角の -6 は左の列に数える
        bottom = [(c, t) for c, t in zip(cs, ts) if t["y"] > oy + LIM * u and t["x"] > ox - LIM * u - 1]
        left = [(c, t) for c, t in zip(cs, ts) if t["x"] < ox - LIM * u]
        self.assertEqual(sorted(int(c) for c, _ in bottom), [-6, -4, -2, 2, 4, 6])
        self.assertEqual(sorted(int(c) for c, _ in left), [-6, -4, -2, 2, 4, 6])
        # 目盛の数字が、その値の方眼の線の位置にある（半目盛より近い）
        for c, t in bottom:
            self.assertLess(abs(self.to_math(fr, t["x"], 0)[0] - int(c)), 0.5, f"x 軸の目盛 {c}")
        for c, t in left:
            self.assertLess(abs(self.to_math(fr, 0, t["y"])[1] - int(c)), 0.5, f"y 軸の目盛 {c}")
        # 軸の名前：x は右の端、y は上の端
        names = {c: t for c, t in zip(cs, ts) if c in ("x", "y")}
        self.assertGreater(names["x"]["x"], ox + (LIM - 0.5) * u)
        self.assertLess(names["y"]["y"], oy - (LIM - 0.5) * u)

    def test_initial_state_starts_at_origin(self):
        # 原点始点のとき、終点の座標がそのまま成分 (3, 2)
        self.check_state((0, 0))
        r = self.readout()
        self.assertEqual(f"({r['end'][0]}, {r['end'][1]})", r["comp"])

    def test_every_start_point(self):
        # 終点が -6〜6 に入る始点すべて（始点 x は -5〜3、y は -5〜4）
        for sx in range(-LIM + 1, LIM - A[0] + 1):
            for sy in range(-LIM + 1, LIM - A[1] + 1):
                self.page.evaluate("([x, y]) => window.__setStart(x, y)", [sx, sy])
                with self.subTest(start=(sx, sy)):
                    self.check_state((sx, sy))

    def test_drag_moves_the_arrow_parallel(self):
        fr = self.frame()
        u = fr[2]
        # 矢印の本体（始点から 1/3 のところ）をつかんで、(-4, -3) 目盛だけ動かす。途中でも形は変わらない
        p0 = self.svg_to_page("#fig", fr[0] + u * 1, fr[1] - u * 2 / 3)
        q = lambda dx, dy: self.svg_to_page("#fig", fr[0] + u * (1 + dx), fr[1] - u * (2 / 3 + dy))
        self.page.mouse.move(*p0)
        self.page.mouse.down()
        self.page.mouse.move(*q(-2, -1), steps=6)
        self.page.wait_for_timeout(self.SETTLE_MS)
        self.check_state((-2, -1))  # ドラッグの途中
        self.page.mouse.move(*q(-4, -3), steps=6)
        self.page.mouse.up()
        self.page.wait_for_timeout(self.SETTLE_MS)
        self.check_state((-4, -3))
        # もう一度：今の矢印をつかんで (+5, +6) 目盛 → 始点 (1, 3)、終点 (4, 5)
        s = self.to_math(fr, *[self.attrs("#arrow circle", ["cx", "cy"])[0][k] for k in ("cx", "cy")])
        a = self.svg_to_page("#fig", fr[0] + u * (s[0] + 1), fr[1] - u * (s[1] + 2 / 3))
        b = self.svg_to_page("#fig", fr[0] + u * (s[0] + 6), fr[1] - u * (s[1] + 2 / 3 + 6))
        self.drag(a, b)
        self.check_state((1, 3))

    def test_drag_far_keeps_the_arrow_in_the_plane(self):
        fr = self.frame()
        u = fr[2]
        p0 = self.svg_to_page("#fig", fr[0] + u * 1, fr[1] - u * 2 / 3)
        # 右上へ大きく：終点が (6, 6) で止まる（始点 (3, 4)）
        self.drag(p0, self.svg_to_page("#fig", fr[0] + u * 9, fr[1] - u * 9), steps=12)
        self.check_state((LIM - A[0], LIM - A[1]))
        # 左下へ大きく：始点が (-5, -5) で止まる
        s = self.readout()["start"]
        a = self.svg_to_page("#fig", fr[0] + u * (s[0] + 1), fr[1] - u * (s[1] + 2 / 3))
        self.drag(a, self.svg_to_page("#fig", fr[0] - u * 9, fr[1] + u * 9), steps=12)
        self.check_state((-LIM + 1, -LIM + 1))

    def test_reset_returns_to_origin(self):
        self.page.evaluate("window.__setStart(-3, 2)")
        self.check_state((-3, 2))
        self.click("#reset", wait_ms=800)
        self.check_state((0, 0))


if __name__ == "__main__":
    unittest.main()
