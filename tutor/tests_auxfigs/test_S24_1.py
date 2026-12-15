"""S24-1「外積の向きと大きさ」：教科書の例 a = (1, 2, 3), b = (2, 5, 8) の外積 a×b = (1, −2, 1)、長さ √6（= 平行四辺形の面積）、
b×a は逆向き。もう 1 つ、図が用意した「見やすい例」a = (2, 0, 0), b = (1, 2, 0)（教科書の例ではない。この 2 つのベクトルだけを
前提にして、外積・面積は Python で計算する）。期待する値は、これらのベクトルから Python（sympy）で計算する。

描いたものの確かめ方（空間の図を平面に描いているので、まず「写し方」を絵そのものから決める）：
- 名前 x, y, z の付いた 3 本の軸の矢印の向きだけから、直交する 3 軸を平行に写す写し方 C（2×3）が、縮尺 g を除いて 1 つに決まる。
- 青 = a、赤 = b の矢印の先・平行四辺形の頂点が g·C·(成分) に来ること（g は 1 つだけ合わせる）。
  軸の名前の取り違え（右手系でなくなる）・ベクトルの取り違え・写し方のゆがみは、ここで合わなくなる。
- 緑の矢印の先が g·C·(外積) × 画面に書いてある倍率 に来ること。外積は Python で計算したもの（a, b の両方に垂直、右ねじの向き）。
- 緑の矢印の目盛りが、もとの長さで 1 ごとにあること（長さ 4 なら 4 等分。見やすい例では方眼のます目 4 つと同じ数になる）。
- 回す向きの黒い曲線を、外積に垂直な平面に戻すと、緑の矢印のまわりを左回り（右ねじを回す向き）に進むこと。

検査していないこと：
- 切り替えの途中（約 0.6 秒のアニメーション）の絵：途中の形は数学の主張ではないので、終わった状態だけを見る。
- 立体に見えるかどうか・ラベルの位置や重なり：人の目の判断（緑の矢印が手前向きなら平行四辺形の上、奥向きなら下に描く順だけ確かめる）。
- 視点は最初の向きとドラッグ 2 通りだけ（すべての向きは試していない。軸が視線と重なる向きでは、この方法では写し方が決まらない）。
- 黒い曲線の矢じりの形（向きは曲線の点の並びで確かめる）。教科書の例では a と b の間の円弧は短すぎて描かれない（緑の矢印のまわりの円だけ）。
"""
from __future__ import annotations

import math
import unittest

import sympy as sp

from harness import FigureCase, norm

A_TB, B_TB = sp.Matrix([1, 2, 3]), sp.Matrix([2, 5, 8])  # 教科書の例
TB_CROSS = sp.Matrix([1, -2, 1])                         # 教科書の例の答え
A_EZ, B_EZ = sp.Matrix([2, 0, 0]), sp.Matrix([1, 2, 0])  # 図の「見やすい例」（xy 平面の上、底辺 2・高さ 2）

SA, SB = "\U0001D552", "\U0001D553"  # 𝕒, 𝕓
BLUE, RED, GREEN, GREY, PARA, BLACK, GRID = "#1340c0", "#c01818", "#0a7a38", "#666", "#888", "#111", "#d0d0d0"

MUTATIONS = [
    ("外積の第 2 成分の符号を逆にする", "p[2]*q[0]-p[0]*q[2]", "p[0]*q[2]-p[2]*q[0]"),
    ("教科書の例の b の成分を変える", "a:[1,2,3], b:[2,5,8]", "a:[1,2,3], b:[2,5,7]"),
    ("切り替えても緑の矢印が逆を向かない", "var nNew=rev?cr(b,a):cr(a,b);", "var nNew=cr(a,b);"),
    ("切り替えても成分の表示が変わらない", "n=rev?cr(b,a):cr(a,b), sq=", "n=cr(a,b), sq="),
    ("緑の矢印を 2 倍でなく 3 倍に描く", "grid:false, K:2}", "grid:false, K:3}"),
    ("回す向きの矢印を逆回りにする", "e2v=nr(cr(nh,e1v))", "e2v=nr(cr(e1v,nh))"),
    ("長さの表示を変える", "('√'+sq)", "('√'+(sq+1))"),
    ("青と赤の矢印を入れ替えて描く", "var pa=pr(a,B), pb=pr(b,B);", "var pa=pr(b,B), pb=pr(a,B);"),
    ("x 軸と y 軸の名前を入れ替える（左手系になる）", "var nm=['x','y','z']", "var nm=['y','x','z']"),
    ("なす角の表示を変える", "Math.round(deg)+'°", "Math.round(deg*2)+'°"),
    ("写し方をゆがめる（上向きの成分の符号）", "u:[-sf*ct,-sf*st,cf]", "u:[-sf*ct,sf*st,cf]"),
    ("見やすい例の方眼の間隔を変える", "pr([gx,0,0],B),pr([gx,2,0],B)", "pr([gx*1.5,0,0],B),pr([gx*1.5,2,0],B)"),
]

_ELS_JS = """els => els.map(e => ({tag: e.tagName.toLowerCase(), points: e.getAttribute('points'),
  x1: e.getAttribute('x1'), y1: e.getAttribute('y1'), x2: e.getAttribute('x2'), y2: e.getAttribute('y2'),
  x: e.getAttribute('x'), y: e.getAttribute('y'), stroke: e.getAttribute('stroke'), sw: e.getAttribute('stroke-width'),
  fill: e.getAttribute('fill'), cap: e.getAttribute('stroke-linecap'), t: e.textContent}))"""


def fl(v) -> list[float]:
    return [float(x) for x in v]


def vec_text(v) -> str:
    return "(" + ", ".join(str(int(x)) for x in v) + ")"


def area(a, b):
    """a, b を 2 辺とする平行四辺形の面積 ‖a‖‖b‖sinθ（外積を使わずに、内積から）。"""
    return sp.sqrt(a.dot(a) * b.dot(b) - a.dot(b) ** 2)


def length_text(v) -> str:
    return str(v) if v.is_Integer else f"√{v ** 2}"


def cross3(u, v):
    return [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]


def dot(u, v):
    return sum(p * q for p, q in zip(u, v))


def dist(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def solve3(rows, rhs) -> list[float]:
    return fl(sp.Matrix(rows).LUsolve(sp.Matrix(rhs)))


class Scene:
    """いま描いてある絵。座標は、原点（青の矢印の根もと）からの、上を正にした px。"""

    def __init__(self, case: "S24"):
        self.els = case.page.locator("#v > *").evaluate_all(_ELS_JS)
        for i, e in enumerate(self.els):
            e["i"] = i
        shaft = [e for e in self.els if e["tag"] == "line" and e["stroke"] == BLUE]
        case.assertEqual(len(shaft), 1, "青の矢印が 1 本でない")
        self.o = (float(shaft[0]["x1"]), float(shaft[0]["y1"]))

    def rel(self, x, y):
        return (float(x) - self.o[0], self.o[1] - float(y))

    def poly(self, e):
        return [self.rel(*p.split(",")) for p in e["points"].split()]

    def polygons(self, fill):
        return [e for e in self.els if e["tag"] == "polygon" and e["fill"] == fill]

    def tip(self, fill):
        """その色の矢印の先（矢じりの三角形の最初の点）。"""
        ps = self.polygons(fill)
        assert len(ps) == 1, f"{fill} の矢じりが 1 つでない: {len(ps)}"
        return self.poly(ps[0])[0]

    def texts(self, fill):
        return [(norm(e["t"]), self.rel(e["x"], e["y"])) for e in self.els if e["tag"] == "text" and e["fill"] == fill]


class S24(FigureCase):
    FID = "S24-1"
    # 座標は 0.1 px に丸めてある（1 点で ±0.05）。軸の向き（先まで 30 px 以上）の誤差が写し方に入り、遠い点（原点から約 200 px）で 0.6 px 程度。
    # 余裕を見て 1.5 px。最初の向きでは、成分が 1 違えば 9 px 以上ずれる（1 単位 17 px 以上 × 軸の縮み 0.52 以上）。
    TOL = 1.5

    # ---- 画面を読む ----
    def view(self, sc: Scene):
        """名前の付いた 3 本の軸の向きから、写し方 C（列 = x, y, z の単位ベクトルの行き先。縮尺 1）。"""
        tips = [sc.poly(e)[0] for e in sc.polygons(GREY)]
        self.assertEqual(len(tips), 3, "軸の矢印が 3 本でない")
        names = dict(sc.texts(GREY))
        self.assertEqual(sorted(names), ["x", "y", "z"])
        d, used = [], set()
        for nm in "xyz":  # 名前にいちばん近い矢印の先が、その名前の軸
            k = min(range(3), key=lambda j: dist(tips[j], names[nm]))
            used.add(k)
            L = math.hypot(*tips[k])
            self.assertGreater(L, 20, f"{nm} 軸が短すぎて向きが読めない")
            d.append((tips[k][0] / L, tips[k][1] / L))
        self.assertEqual(len(used), 3, "軸の名前と矢印が 1 対 1 でない")
        # 直交する単位ベクトル 3 本を平行に写すと Σ c_i c_iᵀ = 単位行列。c_i = √λ_i d_i とおくと λ の連立 1 次方程式
        lam = solve3([[p[0] * p[0] for p in d], [p[1] * p[1] for p in d], [p[0] * p[1] for p in d]], [1, 1, 0])
        self.assertTrue(all(0.02 < v < 1.02 for v in lam), f"3 本の軸が、直交する軸を写した絵になっていない: {lam}")
        c = [(math.sqrt(v) * p[0], math.sqrt(v) * p[1]) for v, p in zip(lam, d)]
        return [[c[0][0], c[1][0], c[2][0]], [c[0][1], c[1][1], c[2][1]]]

    def state(self, a, b):
        """絵・写し方・縮尺。縮尺 g（1 単位の px）は、a, b の矢印の先に 1 つだけ合わせる。"""
        sc = Scene(self)
        C = self.view(sc)
        proj = lambda v: (dot(C[0], fl(v)), dot(C[1], fl(v)))  # noqa: E731
        pa, pb, ta, tb = proj(a), proj(b), sc.tip(BLUE), sc.tip(RED)
        g = (dot(pa, ta) + dot(pb, tb)) / (dot(pa, pa) + dot(pb, pb))
        self.assertGreater(g, 5, "a, b の矢印が、成分どおりの向きに描かれていない")
        return sc, C, g, (lambda v: tuple(g * x for x in proj(v)))

    def lift(self, C, n, p):
        """画面の点（px）を、n に垂直な平面の上の点に戻す（px の単位のまま）。"""
        return solve3([C[0], C[1], fl(n)], [p[0], p[1], 0])

    def readout_now(self):
        return self.text("#ex"), self.text("#ro"), self.text("#bt"), self.text("#be")

    def reverse(self):
        self.click("#bt", wait_ms=900)  # 逆向きに伸びるアニメーション（約 0.6 秒）が終わるまで待つ

    def drag_view(self, dx, dy):
        b = self.page.locator("#v").bounding_box()
        s = (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        self.drag(s, (s[0] + dx, s[1] + dy))

    # ---- 確かめる ----
    def check_readout(self, a, b, rev, name):
        ex, ro, bt, be = self.readout_now()
        frm, to, lab = (b, a, f"{SB}×{SA}") if rev else (a, b, f"{SA}×{SB}")
        n = frm.cross(to)
        self.assertTrue(ex.startswith(f"{name}：{SA} = {vec_text(a)}，{SB} = {vec_text(b)}"), ex)
        self.assertEqual(ro, f"{lab} = {vec_text(n)} 長さ ‖{lab}‖ = {length_text(area(a, b))} = 平行四辺形の面積")
        self.assertEqual(bt, f"{SA}×{SB} にもどす" if rev else f"{SB}×{SA} に切り替え")
        if "なす角" in ex:  # 角度を書くなら、その数が合っていること
            deg = math.degrees(math.acos(float(a.dot(b) / (a.norm() * b.norm()))))
            self.assertIn(f"なす角は約 {round(deg)}°", ex)

    def check_drawing(self, a, b, rev):
        sc, C, g, P = self.state(a, b)
        frm, to = (b, a) if rev else (a, b)
        n = frm.cross(to)
        ex = self.text("#ex")
        # 倍率：画面の注意書きと、緑の矢印の名前の両方に同じことが書いてある
        k = 2 if "長さを2倍" in ex else 1
        green = sc.texts(GREEN)
        self.assertEqual([t for t, _ in green], [(f"{SB}×{SA}" if rev else f"{SA}×{SB}") + (" (2倍)" if k == 2 else "")])
        self.assertNotIn("倍", ex.replace("長さを2倍", ""))
        # a, b の矢印と平行四辺形
        self.assertClose(sc.tip(BLUE), P(a), self.TOL, "青の矢印の先 = a")
        self.assertClose(sc.tip(RED), P(b), self.TOL, "赤の矢印の先 = b")
        para = sc.polygons(PARA)
        self.assertEqual(len(para), 1)
        got = sc.poly(para[0])
        self.assertEqual(len(got), 4)
        for want in ([0, 0, 0], a, a + b, b):
            self.assertLessEqual(min(dist(p, P(want)) for p in got), self.TOL, f"平行四辺形の頂点 {vec_text(want)} が無い")
        # 外積の矢印：Python で計算した外積（a, b に垂直・右ねじの向き）を写した所 × 倍率
        tip = sc.tip(GREEN)
        self.assertClose(tip, [k * v for v in P(n)], self.TOL, "緑の矢印の先 = 倍率 × 外積")
        # 目盛り：もとの長さで 1 ごと（先までの q/‖n‖ の所）。‖n‖ より小さい整数の数だけある
        ticks = [e for e in sc.els if e["tag"] == "line" and e["stroke"] == GREEN and e["sw"] == "2"]
        mids = sorted((sc.rel((float(e["x1"]) + float(e["x2"])) / 2, (float(e["y1"]) + float(e["y2"])) / 2) for e in ticks),
                      key=lambda p: math.hypot(*p))
        ln = float(n.norm())
        self.assertEqual(len(mids), math.ceil(ln) - 1, "目盛りの数")
        for q, m in enumerate(mids, 1):
            self.assertClose(m, [tip[0] * q / ln, tip[1] * q / ln], 0.5, f"目盛り {q}")  # 丸め 0.05 px が 3 点ぶん
        # 名前：青 = 𝕒、赤 = 𝕓（それぞれ自分の矢印の先に近い）。回す向きの名前
        (la, pa), (lb, pb) = sc.texts(BLUE)[0], sc.texts(RED)[0]
        self.assertEqual((la, lb, len(sc.texts(BLUE)), len(sc.texts(RED))), (SA, SB, 1, 1))
        self.assertLess(dist(pa, sc.tip(BLUE)), dist(pa, sc.tip(RED)))
        self.assertLess(dist(pb, sc.tip(RED)), dist(pb, sc.tip(BLUE)))
        self.assertEqual([t for t, _ in sc.texts(BLACK)], [f"{SB}→{SA}" if rev else f"{SA}→{SB}"])
        # 手前・奥：見る人の向き w = (右)×(上)。外積が奥向きなら、緑の矢印を平行四辺形より先に（下に）描く
        w = cross3(C[0], C[1])
        toward = dot(w, fl(n)) / ln
        if abs(toward) > 0.15:
            self.assertEqual(sc.polygons(GREEN)[0]["i"] < para[0]["i"], toward < 0, "緑の矢印と平行四辺形の重ね順")
        return sc, C, g, P

    def check_rotation(self, a, b, rev):
        """黒い曲線（回す向き）が、外積の矢印のまわりを右ねじを回す向き（外積の先から見て左回り）に進む。"""
        sc, C, g, P = self.state(a, b)
        frm, to = (b, a) if rev else (a, b)
        n = frm.cross(to)
        nh = [v / float(n.norm()) for v in fl(n)]
        curves = [e for e in sc.els if e["tag"] == "polyline" and e["stroke"] == BLACK]
        long_ones = 0
        for e in curves:
            pts = sc.poly(e)
            if len(pts) < 8:  # 手前と奥に分けて描いた短い切れはし：丸めの誤差に近いので向きは読まない
                continue
            long_ones += 1
            # 最初の点からの差を、外積に垂直な平面に戻す。左回りなら、扇形に切った三角形の向きがすべて正
            d = [self.lift(C, nh, (p[0] - pts[0][0], p[1] - pts[0][1])) for p in pts[1:]]
            tri = [dot(cross3(d[j], d[j + 1]), nh) for j in range(len(d) - 1)]
            self.assertGreater(sum(tri), 0.9 * sum(abs(t) for t in tri), "回す向きの矢印が右ねじの向きでない")
            self.assertGreater(sum(tri), 4, "回す向きの矢印が小さすぎて向きが読めない")  # px²
        self.assertGreaterEqual(long_ones, 1, "回す向きの矢印が無い")
        return sc, C, g, nh, frm, to

    # ---- テスト ----
    def test_textbook_values(self):
        for a, b, want in ((A_TB, B_TB, TB_CROSS), (A_EZ, B_EZ, sp.Matrix([0, 0, 4]))):
            n = a.cross(b)
            self.assertEqual(n, want)
            self.assertEqual((n.dot(a), n.dot(b)), (0, 0))                 # a, b の両方に垂直
            self.assertGreater(sp.Matrix.hstack(a, b, n).det(), 0)         # a, b, a×b が右手系
            self.assertEqual(n.norm(), area(a, b))                         # 長さ = 平行四辺形の面積
            self.assertEqual(b.cross(a), -n)
        self.assertEqual(area(A_TB, B_TB), sp.sqrt(6))
        self.assertEqual(area(A_EZ, B_EZ), 4)

    def test_static_text(self):
        body = self.body_text()
        self.assertEqual(self.text("h1"), "外積の向きと大きさ")
        self.assertIn(f"見るポイント：{SA} を {SB} へ回す右ねじの向き、長さは平行四辺形の面積", body)
        ex, ro, bt, be = self.readout_now()
        self.assertEqual(ex, f"教科書の例：{SA} = (1, 2, 3)，{SB} = (2, 5, 8) なす角は約 4° で、とても細い平行四辺形 "
                             "緑の矢印は見やすいよう長さを2倍にして表示")
        self.assertEqual(ro, f"{SA}×{SB} = (1, -2, 1) 長さ ‖{SA}×{SB}‖ = √6 = 平行四辺形の面積")
        self.assertEqual((bt, be), (f"{SB}×{SA} に切り替え", "見やすい例に切り替え"))
        self.assertTrue(self.page.locator("#tip").is_visible())

    def test_readout_follows_the_switches(self):
        self.check_readout(A_TB, B_TB, False, "教科書の例")
        self.reverse()
        self.check_readout(A_TB, B_TB, True, "教科書の例")
        self.assertIn("(-1, 2, -1)", self.text("#ro"))
        self.reverse()
        self.check_readout(A_TB, B_TB, False, "教科書の例")
        self.reverse()
        self.click("#be")  # 例を替えると a×b にもどる
        self.check_readout(A_EZ, B_EZ, False, "見やすい例")
        self.assertEqual(self.text("#be"), "教科書の例にもどす")
        self.assertFalse(self.page.locator("#tip").is_visible())
        self.reverse()
        self.check_readout(A_EZ, B_EZ, True, "見やすい例")
        self.assertIn("(0, 0, -4)", self.text("#ro"))
        self.click("#be")
        self.check_readout(A_TB, B_TB, False, "教科書の例")

    def test_textbook_example_drawing(self):
        self.check_drawing(A_TB, B_TB, False)
        self.check_rotation(A_TB, B_TB, False)
        self.reverse()
        self.check_drawing(A_TB, B_TB, True)
        self.check_rotation(A_TB, B_TB, True)

    def test_easy_example_drawing(self):
        self.click("#be")
        for rev in (False, True):
            if rev:
                self.reverse()
            self.check_drawing(A_EZ, B_EZ, rev)
            sc, C, g, nh, frm, to = self.check_rotation(A_EZ, B_EZ, rev)
            # a と b の間の円弧（端を丸めていない黒い曲線）：回し始めのベクトルの上から始まり、もう一方へ向かって、なす角のぶんだけ回る
            arcs = [e for e in sc.els if e["tag"] == "polyline" and e["stroke"] == BLACK and e["cap"] is None]
            self.assertEqual(len(arcs), 1, "a と b の間の円弧が無い")
            f, theta = fl(frm), math.acos(float(frm.dot(to) / (frm.norm() * to.norm())))
            ang = []
            for p in sc.poly(arcs[0]):
                x = self.lift(C, nh, p)
                ang.append(math.atan2(dot(cross3(f, x), nh), dot(f, x)))
            self.assertLess(abs(ang[0]), 0.03, "円弧が回し始めのベクトルの上から始まっていない")
            self.assertTrue(all(q > p for p, q in zip(ang, ang[1:])), "円弧が一方向に回っていない")
            self.assertTrue(0.9 * theta < ang[-1] < theta + 0.03, f"円弧の終わり {ang[-1]:.3f} / なす角 {theta:.3f}")

    def test_easy_example_grid_counts_the_area(self):
        self.click("#be")
        sc, C, g, P = self.state(A_EZ, B_EZ)
        ez = [0.0, 0.0, 1.0]
        back = lambda p: [v / g for v in self.lift(C, ez, p)][:2]  # noqa: E731  xy 平面の上の座標（単位）に戻す
        grid = [e for e in sc.els if e["tag"] == "line" and e["stroke"] == GRID]
        xs, ys = set(), set()
        for e in grid:
            p, q = back(sc.rel(e["x1"], e["y1"])), back(sc.rel(e["x2"], e["y2"]))
            for v in p + q:  # 0.1 px の丸めは 0.01 単位より小さい。0.05 単位まで許す
                self.assertLess(abs(v - round(v)), 0.05, "方眼の線の端が格子点でない")
            p, q = [round(v) for v in p], [round(v) for v in q]
            self.assertTrue((p[0] == q[0]) != (p[1] == q[1]), "方眼の線が軸に平行でない")
            (xs if p[0] == q[0] else ys).add(p[0] if p[0] == q[0] else p[1])
        # 間隔 1 の方眼が、平行四辺形（x: 0〜3、y: 0〜2）をおおっている
        self.assertEqual((sorted(xs), sorted(ys)), ([0, 1, 2, 3], [0, 1, 2]))
        # 描いた平行四辺形を方眼の座標に戻して、面積（くつひも公式）= 表示している長さ 4
        v = [back(p) for p in sc.poly(sc.polygons(PARA)[0])]
        shoelace = abs(sum(v[i][0] * v[(i + 1) % 4][1] - v[(i + 1) % 4][0] * v[i][1] for i in range(4))) / 2
        self.assertClose(shoelace, float(area(A_EZ, B_EZ)), 0.1, "描いた平行四辺形の面積")  # 頂点の誤差 0.01 単位 × 辺の長さ
        self.assertIn("‖ = 4 = 平行四辺形の面積", self.text("#ro"))

    def test_dragging_turns_the_view_but_not_the_mathematics(self):
        for easy, a, b, moves in ((False, A_TB, B_TB, ((80, 40), (-230, -110))), (True, A_EZ, B_EZ, ((60, -50), (-140, 90)))):
            if easy:
                self.click("#be")
            before, c0 = self.readout_now(), self.state(a, b)[1]
            for rev, (dx, dy) in zip((False, True), moves):
                if rev:
                    self.reverse()
                    before = self.readout_now()
                self.drag_view(dx, dy)
                with self.subTest(easy=easy, rev=rev):
                    self.assertEqual(self.readout_now(), before, "視点を回したら数の表示が変わった")
                    c1 = self.check_drawing(a, b, rev)[1]
                    self.assertGreater(max(abs(p - q) for r0, r1 in zip(c0, c1) for p, q in zip(r0, r1)), 0.1, "視点が回っていない")
                    self.check_rotation(a, b, rev)
                    c0 = c1


if __name__ == "__main__":
    unittest.main()
