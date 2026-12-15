"""S02-1「a+b と b+a」：平行四辺形 ABCD で、a → b の順につないでも b → a の順につないでも、同じ点 C に着く（交換法則）。
教科書のこの節には数の例が無いので、数は図の計画の a = (4, 1), b = (1, 3)（A は原点）を使う。
点と矢印の関係は教科書の例題 1.1 の置き方（a = AB = DC, b = BC = AD）から Python で計算する。
座標は、図に描いてある格子と軸（1 目盛り = 格子 1 本ぶん）で読む。図の JavaScript の座標の式は使わない。

検査していないこと：
- 有向線分の記号の上の矢印（AB の上の →）：CSS の飾りで、文字としては読めない。
- 色・破線・線の太さ（a は黒の実線、b は青の破線、和は赤の太線）：見た目の区別で、数学の内容ではない。
- 動いている途中の矢印のなめらかさ・速さ：途中でも成分が変わらないことだけを確かめる。
"""
from __future__ import annotations

import math
import unittest

from harness import FigureCase, norm

A_VEC = (4, 1)  # 図の計画の a
B_VEC = (1, 3)  # 図の計画の b


def add(u, v):
    return (u[0] + v[0], u[1] + v[1])


def sub(u, v):
    return (u[0] - v[0], u[1] - v[1])


def cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def dist(u, v):
    return math.hypot(u[0] - v[0], u[1] - v[1])


SUM = add(A_VEC, B_VEC)
# 例題 1.1 の置き方：a = AB, b = BC, b = AD（A は原点）
PTS = {"A": (0, 0), "B": A_VEC, "C": add(A_VEC, B_VEC), "D": B_VEC}
# つなぐ順ごとの、a・b の矢印の（始点, 終点）と、下の式の表示
ORDER = {
    "a+b": {"a": ("A", "B"), "b": ("B", "C"), "text": "a+b=AB+BC=AC"},
    "b+a": {"b": ("A", "D"), "a": ("D", "C"), "text": "b+a=AD+DC=AC"},
}

TOL = 0.02  # 図は座標を丸めずに置く。小数の計算の誤差だけ見込んで 0.02 目盛り（1 目盛りは 38 px ほど）

MUTATIONS = [
    ("b の成分を変える（描く側）", "var a = [4,1], b = [1,3];", "var a = [4,1], b = [1,2];"),
    ("和の第 2 成分の式を変える", "var sum = [a[0]+b[0], a[1]+b[1]];", "var sum = [a[0]+b[0], a[1]-b[1]];"),
    ("画面の b の成分の表示を変える", '<span class="cB"><b>b</b> = (1, 3)</span>', '<span class="cB"><b>b</b> = (3, 1)</span>'),
    ("点 D の位置を変える", "var D = [A[0]+b[0], A[1]+b[1]];", "var D = [A[0]+b[0], A[1]+a[1]];"),
    ("b の矢印の終点の式を変える", "bE=[bS[0]+b[0], bS[1]+b[1]];", "bE=[bS[0]+b[0], bS[1]+a[1]];"),
    ("入れかえたあとの a の始点を変える", "var aS = lerp(A,D,t)", "var aS = lerp(A,B,t)"),
    ("入れかえたあとの式の表示を変える", "ar('DC')", "ar('DB')"),
    ("和の矢印の名前を入れ替える", 'state===0 ? "a+b" : "b+a"', 'state===0 ? "b+a" : "a+b"'),
    ("和の矢印の行き先を変える", "segS.set(A,C,11);", "segS.set(A,B,11);"),
    ("点 B の名前を別の点に付ける", 'txt(X(B[0])+8,Y(B[1])+18,"B"', 'txt(X(D[0])+8,Y(D[1])+18,"B"'),
    ("縦の目盛りの数を変える", "txt(X(0)-7,Y(v)+5,String(v)", "txt(X(0)-7,Y(v)+5,String(v+1)"),
]

# 図に描いてあるものを、1 回の呼び出しでまとめて読む（動いている途中でも、同じ瞬間の値がそろう）
READ = r"""() => {
  const svg = document.querySelector('#fig');
  const n = (e, k) => parseFloat(e.getAttribute(k));
  const pts = s => s.trim().split(/\s+/).map(p => p.split(',').map(Number));
  return {
    lines: [...svg.querySelectorAll(':scope > line')].map(l => (
      {x1: n(l, 'x1'), y1: n(l, 'y1'), x2: n(l, 'x2'), y2: n(l, 'y2'), stroke: l.getAttribute('stroke')})),
    arrows: [...svg.querySelectorAll(':scope > g')].map(g => {
      const l = g.querySelector('line');
      return {x1: n(l, 'x1'), y1: n(l, 'y1'), head: pts(g.querySelector('polygon').getAttribute('points'))}; }),
    circles: [...svg.querySelectorAll('circle')].map(c => [n(c, 'cx'), n(c, 'cy')]),
    frames: [...svg.querySelectorAll(':scope > polygon')].map(p => pts(p.getAttribute('points'))),
    texts: [...svg.querySelectorAll('text')].map(t => ({s: t.textContent, x: n(t, 'x'), y: n(t, 'y')})),
    state: document.querySelector('#state').innerText,
    busy: document.querySelector('#swap').disabled,
  };
}"""


class S02(FigureCase):
    FID = "S02-1"

    # ---- 読む ----
    def read(self) -> dict:
        """図を読んで、格子の目盛りの座標（数学の向き）に直す。"""
        d = self.page.evaluate(READ)
        grid = [l for l in d["lines"] if l["stroke"] == "#e2e2e2"]
        axes = [l for l in d["lines"] if l["stroke"] == "#777"]
        gx = sorted({l["x1"] for l in grid if l["x1"] == l["x2"]})
        gy = sorted({l["y1"] for l in grid if l["y1"] == l["y2"]}, reverse=True)  # 下から上へ
        self.assertGreaterEqual(len(gx), 3)
        self.assertGreaterEqual(len(gy), 3)
        ux, uy = (gx[-1] - gx[0]) / (len(gx) - 1), (gy[0] - gy[-1]) / (len(gy) - 1)
        for i, x in enumerate(gx):  # 格子は等間隔
            self.assertAlmostEqual(x, gx[0] + i * ux, delta=0.01)
        for j, y in enumerate(gy):
            self.assertAlmostEqual(y, gy[0] - j * uy, delta=0.01)
        # 軸（濃い線）は、格子のいちばん左の縦線・いちばん下の横線の上：そこが原点
        self.assertEqual(sorted(l["x1"] for l in axes if l["x1"] == l["x2"]), [gx[0]])
        self.assertEqual(sorted(l["y1"] for l in axes if l["y1"] == l["y2"]), [gy[0]])

        def m(p):
            return ((p[0] - gx[0]) / ux, (gy[0] - p[1]) / uy)

        arrows = []
        for a in d["arrows"]:
            start = (a["x1"], a["y1"])
            tip = max(a["head"], key=lambda p: dist(p, start))  # 矢じりの 3 点のうち、始点からいちばん遠い点が先端
            arrows.append((m(start), m(tip)))
        return {
            "size": (len(gx) - 1, len(gy) - 1),
            "arrows": arrows,
            "circles": [m(c) for c in d["circles"]],
            "frames": [[m(p) for p in f] for f in d["frames"]],
            "texts": [(t["s"], m((t["x"], t["y"]))) for t in d["texts"]],
            "px": {"texts": d["texts"], "ox": gx[0], "oy": gy[0]},
            "state": norm(d["state"]).replace(" ", ""),
            "busy": d["busy"],
        }

    def text_at(self, d: dict, s: str) -> tuple[float, float]:
        hit = [p for t, p in d["texts"] if t == s]
        self.assertEqual(len(hit), 1, f"図の中の文字 {s!r} がちょうど 1 つでない")
        return hit[0]

    def arrow_named(self, d: dict, name: str) -> int:
        """その名前の文字がいちばん近くに付いている矢印（矢印のまん中との距離で決める）。戻り値は矢印の番号。"""
        p = self.text_at(d, name)
        mids = [((s[0] + t[0]) / 2, (s[1] + t[1]) / 2) for s, t in d["arrows"]]
        return min(range(len(mids)), key=lambda i: dist(mids[i], p))

    def swap(self):
        self.click("#swap", wait_ms=0)
        self.page.wait_for_function("!document.querySelector('#swap').disabled", timeout=5000)
        self.page.wait_for_timeout(60)

    # ---- 確かめる ----
    def check_points(self, d: dict):
        """4 点・点の名前・平行四辺形の枠・「ここは変わらない」の注記。つなぐ順によらない。"""
        self.assertEqual(len(d["circles"]), 4)
        for name, want in PTS.items():
            with self.subTest(point=name):
                near = min(d["circles"], key=lambda c: dist(c, self.text_at(d, name)))  # 名前がいちばん近くに付いている点
                self.assertClose(near, want, TOL, f"点 {name}")
                self.assertLessEqual(want[0], d["size"][0])  # 格子の中に見えている
                self.assertLessEqual(want[1], d["size"][1])
        # 枠は A, B, C, D をこの順に回る四角形（どこから・どちら回りでもよい）
        self.assertEqual(len(d["frames"]), 1)
        f, ring = d["frames"][0], [PTS[k] for k in "ABCD"]
        self.assertEqual(len(f), 4)
        k = min(range(4), key=lambda i: dist(f[i], ring[0]))
        cands = [[f[(k + s * i) % 4] for i in range(4)] for s in (1, -1)]
        self.assertTrue(any(all(dist(p, q) <= TOL for p, q in zip(c, ring)) for c in cands), f"枠が ABCD でない: {f}")
        # 向かい合う辺が同じベクトル：AB = DC = a, AD = BC = b（平行四辺形）
        self.assertEqual(sub(PTS["B"], PTS["A"]), sub(PTS["C"], PTS["D"]))
        self.assertEqual(sub(PTS["D"], PTS["A"]), sub(PTS["C"], PTS["B"]))
        # 「ここは変わらない」は点 C に付いている
        note = self.text_at(d, "ここは変わらない")
        self.assertClose(min(d["circles"], key=lambda c: dist(c, note)), PTS["C"], TOL, "注記の付いている点")

    def check_order(self, d: dict, order: str):
        """つなぐ順 order（"a+b" か "b+a"）の状態：a・b の矢印の位置と成分、和の矢印、下の式。"""
        other = "b+a" if order == "a+b" else "a+b"
        self.assertEqual(d["state"], ORDER[order]["text"])
        self.assertEqual(len(d["arrows"]), 3)
        self.assertFalse(any(t == other for t, _ in d["texts"]), f"和の矢印の名前が {other} のまま")
        ia, ib, isum = self.arrow_named(d, "a"), self.arrow_named(d, "b"), self.arrow_named(d, order)
        self.assertEqual(len({ia, ib, isum}), 3, "名前の付いた矢印が 3 本に分かれない")
        for name, i, vec in (("a", ia, A_VEC), ("b", ib, B_VEC)):
            start, tip = d["arrows"][i]
            p, q = ORDER[order][name]
            self.assertClose(start, PTS[p], TOL, f"{order}：{name} の始点（点 {p}）")
            self.assertClose(tip, PTS[q], TOL, f"{order}：{name} の終点（点 {q}）")
            self.assertClose(sub(tip, start), vec, TOL, f"{order}：{name} の成分")
        # 2 本をつないだ先は、どちらの順でも (a1 + b1, a2 + b2) = 点 C
        last = d["arrows"][ib if order == "a+b" else ia][1]
        self.assertClose(last, SUM, TOL, "つないだ先")
        # 和の矢印：A から C の向き。C に着く矢じりと重ならないよう、図は C の少し手前で止めている。
        # 向きは正確に（外積 0）、長さは |AC| の 9 割以上で C を越えない、で確かめる
        start, tip = d["arrows"][isum]
        v = sub(tip, start)
        self.assertClose(start, PTS["A"], TOL, "和の矢印の始点")
        self.assertLess(abs(cross(v, SUM)) / (math.hypot(*v) * math.hypot(*SUM)), 0.002, "和の矢印の向きが AC でない")
        self.assertGreater(v[0] * SUM[0] + v[1] * SUM[1], 0)
        self.assertGreaterEqual(math.hypot(*v) / math.hypot(*SUM), 0.9)
        self.assertLessEqual(math.hypot(*v) / math.hypot(*SUM), 1 + TOL)

    # ---- テスト ----
    def test_textbook_relations(self):
        # テストが使う点の置き方そのもの：a = AB = DC, b = BC = AD、どちらの順でも AC = (a1 + b1, a2 + b2)
        self.assertEqual(sub(PTS["B"], PTS["A"]), A_VEC)
        self.assertEqual(sub(PTS["C"], PTS["D"]), A_VEC)
        self.assertEqual(sub(PTS["C"], PTS["B"]), B_VEC)
        self.assertEqual(sub(PTS["D"], PTS["A"]), B_VEC)
        self.assertEqual(add(A_VEC, B_VEC), add(B_VEC, A_VEC))
        self.assertEqual(sub(PTS["C"], PTS["A"]), (A_VEC[0] + B_VEC[0], A_VEC[1] + B_VEC[1]))

    def test_static_text(self):
        self.assertEqual(self.text("h1").replace(" ", ""), "a+bとb+a")
        self.assertEqual(self.text("#point"), "見るポイント：つなぐ順を変えても、矢印の先は同じ点Cに着く")
        vals = [norm(s) for s in self.page.locator("#vals span").all_inner_texts()]
        self.assertEqual(vals, [f"a = ({A_VEC[0]}, {A_VEC[1]})", f"b = ({B_VEC[0]}, {B_VEC[1]})", f"和 = ({SUM[0]}, {SUM[1]})"])
        self.assertEqual(self.text("#swap"), "順を入れかえる")

    def test_tick_numbers_sit_on_their_grid_lines(self):
        d = self.read()
        px = d["px"]
        ticks_x = [(t["s"], m) for t, (_, m) in zip(px["texts"], d["texts"]) if t["s"].isdigit() and t["y"] > px["oy"]]
        ticks_y = [(t["s"], m) for t, (_, m) in zip(px["texts"], d["texts"]) if t["s"].isdigit() and t["x"] < px["ox"]]
        self.assertGreaterEqual(len(ticks_x), 2)
        self.assertGreaterEqual(len(ticks_y), 2)
        for s, m in ticks_x:  # 数字は目盛りの真下（中央ぞろえ）
            self.assertLessEqual(abs(m[0] - int(s)), 0.05, f"x 軸の {s}")
        for s, m in ticks_y:  # 文字の下端の位置で読むので、文字の高さの半分（数 px）を見込んで 0.3 目盛り。1 目盛りずれれば落ちる
            self.assertLessEqual(abs(m[1] - int(s)), 0.3, f"y 軸の {s}")
        # 軸の名前：x は右の端、y は上の端
        self.assertGreater(self.text_at(d, "x")[0], d["size"][0])
        self.assertGreater(self.text_at(d, "y")[1], d["size"][1])

    def test_first_order_a_then_b(self):
        d = self.read()
        self.check_points(d)
        self.check_order(d, "a+b")

    def test_swapped_order_b_then_a_reaches_the_same_point(self):
        self.swap()
        d = self.read()
        self.check_points(d)
        self.check_order(d, "b+a")

    def test_swapping_twice_returns_to_the_first_order(self):
        self.swap()
        self.swap()
        d = self.read()
        self.check_points(d)
        self.check_order(d, "a+b")

    def test_components_do_not_change_while_the_arrows_move(self):
        d0 = self.read()
        ia, ib, isum = self.arrow_named(d0, "a"), self.arrow_named(d0, "b"), self.arrow_named(d0, "a+b")
        sum0 = d0["arrows"][isum]
        self.click("#swap", wait_ms=0)
        moving = 0
        for _ in range(60):
            d = self.read()
            (sa, ta), (sb, tb) = d["arrows"][ia], d["arrows"][ib]
            # 平行移動するだけ：途中でも a は (4, 1)、b は (1, 3) のまま
            self.assertClose(sub(ta, sa), A_VEC, TOL, "動いている途中の a の成分")
            self.assertClose(sub(tb, sb), B_VEC, TOL, "動いている途中の b の成分")
            # 和の矢印と 4 点は動かない
            self.assertClose(d["arrows"][isum][0] + d["arrows"][isum][1], sum0[0] + sum0[1], TOL, "和の矢印")
            self.assertEqual(len(d["circles"]), 4)
            for c, c0 in zip(d["circles"], d0["circles"]):
                self.assertClose(c, c0, TOL, "点")
            if dist(sa, PTS["A"]) > 0.05 and dist(sa, PTS["D"]) > 0.05:
                moving += 1  # a の始点が A と D の間にある＝動いている途中を読めた
            if not d["busy"]:
                break
            self.page.wait_for_timeout(50)
        self.assertFalse(d["busy"], "動きが終わらない")
        self.assertGreaterEqual(moving, 3, "動いている途中を読めていない")
        self.check_order(self.read(), "b+a")


if __name__ == "__main__":
    unittest.main()
