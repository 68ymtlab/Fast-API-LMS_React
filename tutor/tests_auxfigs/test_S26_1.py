"""S26-1「向きが変わらない方向を探す」：教科書の例の行列 A = (1 1; 4 1) で、x を回したときの Ax と、そろう向き（固有ベクトル）。
期待する値は、この行列から Python で計算する。

検査していないこと：
- 「そろう向きへ」のボタンで回っている途中の絵（止まったあとの状態だけ確かめる）。
- W₃・W₋₁ の文字が、どちらの点線の近くにあるか（文字の位置は検査しない決まり。文字の並びの順と、点線そのものの向きは確かめる）。
- 色・線の太さ・破線の模様そのもの（要素を選ぶのにだけ色を使う）。
"""
from __future__ import annotations

import math
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

A = sp.Matrix([[1, 1], [4, 1]])  # 教科書の例の行列
EIG = {3: sp.Matrix([1, 2]), -1: sp.Matrix([1, -2])}  # 固有値 → 固有ベクトル（下の test_textbook_values で確かめる）

MUTATIONS = [
    ("行列の成分を変える", "var A=[[1,1],[4,1]];", "var A=[[1,1],[4,2]];"),
    ("Ax の第 2 成分の式を変える", "a2=A[1][0]*x1+A[1][1]*x2;", "a2=A[1][0]*x1-A[1][1]*x2;"),
    ("そろう向きを変える", "[[1,2],[1,-2],[-1,-2],[-1,2]]", "[[1,2],[1,-1],[-1,-2],[-1,1]]"),
    ("λ の表示を入れ替える", "(r===3)?", "(r===-1)?"),
    ("画面の行列の表示を変える", "<span>4&nbsp;&nbsp;1</span>", "<span>4&nbsp;&nbsp;2</span>"),
    ("描く点線の傾きを変える", 'line(2,"5 4");', 'line(1,"5 4");'),
    ("直線の式の表示を変える", '[["x",0],["2",1],[" = −2x",0],["1",1]]', '[["x",0],["2",1],[" = −3x",0],["1",1]]'),
]


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


class S26(FigureCase):
    FID = "S26-1"

    def state(self):
        """画面の x・Ax（数値）、描いた矢印（青の実線 = x、赤の破線 = Ax）、メッセージ。"""
        x, ax = nums(self.text("#rx").split("=")[1]), nums(self.text("#rax").split("=")[1])
        ls = self.lines("#vecs line")
        blue = [l for l in ls if l["stroke"] == "#1a3fb0"][-1]
        red = [l for l in ls if l["stroke"] == "#c01f1f"][-1]
        return x, ax, (blue["dx"], blue["dy"]), (red["dx"], red["dy"]), self.text("#msg")

    def test_textbook_values(self):
        # テストが使う固有値・固有ベクトルそのものを、行列から確かめる
        self.assertEqual({int(k): int(v) for k, v in A.eigenvals().items()}, {3: 1, -1: 1})
        for lam, v in EIG.items():
            self.assertEqual(A * v, lam * v)

    def test_static_text_matches_the_matrix(self):
        body = self.body_text()
        self.assertIn("本文の例：A = 1 1 4 1", body)
        self.assertRegex(body, r"λ = -1, 3")
        labels = " ".join(self.svg_text("#fig"))
        self.assertIn("x2 = 2x1", norm(labels).replace("x 2", "x2"))
        self.assertIn("x2 = -2x1", norm(labels))
        # W_3 が x2 = 2x1、W_{-1} が x2 = -2x1 の側に書いてある（文字の並びの順）
        self.assertLess(labels.index("W3"), labels.index("x2 = 2x1"))
        self.assertLess(labels.index("W-1"), labels.index("x2 = -2x1"))

    def test_ax_is_a_times_x_at_many_angles(self):
        for deg in (0, 20, 45, 90, 137, 180, 200, 251, 300, 359):
            self.set_range("#ang", deg)
            x, ax, dx, dax, msg = self.state()
            with self.subTest(deg=deg):
                want = A * sp.Matrix(x)
                # 画面の x は小数 2 桁：誤差 0.005 ずつ → Ax では最大 (4+1)*0.005、表示の丸め 0.005 を足して 0.03
                self.assertClose(ax, [float(want[0]), float(want[1])], 0.035, "Ax の表示")
                # 画面の x の向きが、スライダーの角度どおり
                self.assertLess(abs(math.degrees(math.atan2(x[1], x[0])) % 360 - deg), 0.6)
                # 描いた矢印：x の矢印に A を掛けたものが Ax の矢印（px のまま比べる。線形なので縮尺によらない）
                wdx = A * sp.Matrix(dx)
                self.assertClose(dax, [float(wdx[0]), float(wdx[1])], 0.6, "Ax の矢印")
                # 描いた x の矢印の向きが、画面の x の数値と同じ
                self.assertLess(abs(cross(dx, x)) / (math.hypot(*dx) * math.hypot(*x)), 0.01)
                self.assertGreater(dx[0] * x[0] + dx[1] * x[1], 0)

    def test_not_aligned_away_from_eigen_directions(self):
        targets = [math.degrees(math.atan2(float(s * v[1]), float(s * v[0]))) % 360 for v in EIG.values() for s in (1, -1)]
        for deg in range(0, 360, 7):
            if min(min(abs(deg - t), 360 - abs(deg - t)) for t in targets) <= 2.5:
                continue
            self.set_range("#ang", deg)
            x, ax, dx, dax, msg = self.state()
            with self.subTest(deg=deg):
                self.assertEqual(msg, "", "そろっていない向きで「そろった」の表示が出た")
                self.assertGreater(abs(cross(dx, dax)) / (math.hypot(*dx) * math.hypot(*dax)), 0.03, "描いた x と Ax が同じ直線上")

    def test_snap_button_visits_the_four_eigen_directions_with_the_right_lambda(self):
        seen = set()
        for _ in range(4):
            self.click("#snap", wait_ms=900)
            x, ax, dx, dax, msg = self.state()
            lam = 3 if "λ = 3" in msg else (-1 if "λ = -1" in msg else None)
            self.assertIsNotNone(lam, f"そろった表示が無い: {msg!r}")
            v = EIG[lam]
            # x が、その固有値の固有ベクトルの向きにある
            self.assertLess(abs(cross(x, (float(v[0]), float(v[1])))) / math.hypot(*x) / float(v.norm()), 0.01)
            self.assertClose(ax, [lam * x[0], lam * x[1]], 0.035, "Ax = λx")
            self.assertClose(dax, [lam * dx[0], lam * dx[1]], 0.6, "描いた Ax = λ × 描いた x")
            self.assertIn("Ax = 3x" if lam == 3 else "Ax = -x", msg)
            self.assertIn("W3" if lam == 3 else "W-1", msg.replace(" ", ""))
            seen.add((lam, x[0] > 0))
        self.assertEqual(seen, {(3, True), (3, False), (-1, True), (-1, False)})

    def test_drawn_dotted_lines_are_the_two_eigen_directions(self):
        eig = self.lines("#eig line")
        self.assertEqual(len(eig), 2, "点線が 2 本でない")
        used = {}
        for _ in range(4):
            self.click("#snap", wait_ms=900)
            x, ax, dx, dax, msg = self.state()
            lam = 3 if "λ = 3" in msg else -1
            # そろったときの x の矢印は、点線のちょうど 1 本と平行（描いた線どうしで比べるので縮尺によらない）
            par = [i for i, l in enumerate(eig)
                   if abs(cross(dx, (l["dx"], l["dy"]))) / (math.hypot(*dx) * math.hypot(l["dx"], l["dy"])) < 0.01]
            self.assertEqual(len(par), 1, f"λ = {lam} の向きの点線が 1 本でない")
            used.setdefault(lam, set()).add(par[0])
            # 点線は原点（x の矢印の始点）を通る
            blue = [l for l in self.lines("#vecs line") if l["stroke"] == "#1a3fb0"][-1]
            for l in eig:
                off = cross((blue["x1"] - l["x1"], -(blue["y1"] - l["y1"])), (l["dx"], l["dy"])) / math.hypot(l["dx"], l["dy"])
                self.assertLess(abs(off), 0.6, "点線が原点を通らない")
        # λ = 3 と λ = −1 で、別の点線
        self.assertEqual({k: len(v) for k, v in used.items()}, {3: 1, -1: 1})
        self.assertNotEqual(used[3], used[-1])

    def test_slider_near_an_eigen_direction_snaps_to_it(self):
        self.set_range("#ang", 63)  # (1, 2) の向きは 63.43°
        x, ax, dx, dax, msg = self.state()
        self.assertIn("λ = 3", msg)
        self.assertClose(ax, [3 * x[0], 3 * x[1]], 0.035)


if __name__ == "__main__":
    unittest.main()
