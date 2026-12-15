"""S21-1「なす角で内積の符号が変わる」：教科書の例 ‖a‖ = 3, ‖b‖ = 4, なす角 45° のとき内積 6√2 を出発点に、
a = (3, 0) を固定し、b（長さ 4）の向きを変えたときの ‖a‖‖b‖cosθ と a1b1 + a2b2。
期待する値は、この 2 本のベクトルの長さと角から Python（sympy）で計算する。

検査していないこと：
- 扇形の色（内積が正で暖色・負で寒色）：色そのものは検査しない決まりのため。符号は文のメッセージで確かめる。
- 文字の置き場所（θ の値・ラベル 𝕒・𝕓・B の位置）：レイアウトの検査はしない決まりのため。
"""
from __future__ import annotations

import math
import re
import unittest

import sympy as sp

from harness import FigureCase, norm, nums

NA, NB = 3, 4                       # 教科書の例の長さ ‖a‖, ‖b‖
A_VEC = (3, 0)                      # 図で固定する a（長さ 3）
EX_DEG, EX_DOT = 45, 6 * sp.sqrt(2)  # 教科書の例：45° のとき 6√2

MUTATIONS = [
    ("a の成分を変える", "var A=[3,0];", "var A=[3,1];"),
    ("‖a‖‖b‖cosθ の式を sin にする", "var dot1=3*RB*Math.cos(th);", "var dot1=3*RB*Math.sin(th);"),
    ("45° の正確な値を変える", "45:'6\\u221a2'", "45:'6\\u221a3'"),
    ("135° の正確な値の符号を落とす", "135:'\\u22126\\u221a2'", "135:'6\\u221a2'"),
    ("直交の表示を出す角を変える", "if(deg===90){", "if(deg===89){"),
    ("b の長さを変える", "var b1=RB*Math.cos(ph), b2=RB*Math.sin(ph);", "var b1=RB*Math.cos(ph), b2=0.9*RB*Math.sin(ph);"),
    ("描く b の矢印の先をずらす", "vb.setAttribute('x2',X(b1));", "vb.setAttribute('x2',X(b1*1.1));"),
    ("扇形の弧を反対側にふくらませる", "var sweep=(ph>0)?0:1;", "var sweep=(ph>0)?1:0;"),
    ("画面の ‖b‖ の表示を変える", "‖ = 4</p>", "‖ = 5</p>"),
]


def exact_dot(deg: int):
    """‖a‖‖b‖cosθ の正確な値（sympy）。"""
    return sp.nsimplify(NA * NB * sp.cos(sp.rad(deg)))


def parse_surd(s: str):
    """画面の「−6√2」「6√3」「6」などを sympy の数に。"""
    s = norm(s).replace(" ", "")
    m = re.fullmatch(r"(-?)(\d+)(?:√(\d+))?", s)
    if not m:
        raise ValueError(f"正確な値が読めない: {s!r}")
    v = sp.Integer(int(m.group(2))) * (sp.sqrt(int(m.group(3))) if m.group(3) else 1)
    return -v if m.group(1) else v


def angle_deg(u, v) -> float:
    c = (u[0] * v[0] + u[1] * v[1]) / (math.hypot(*u) * math.hypot(*v))
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


class S21(FigureCase):
    FID = "S21-1"

    def state(self):
        """画面の b（数値）・角・2 つの内積の値・メッセージと、描いた a・b の矢印と点 B。"""
        b = (nums(self.text("#b1"))[0], nums(self.text("#b2"))[0])
        thd = nums(self.text("#thd"))[0]
        v1 = self.text("#v1")
        v2 = nums(self.text("#v2"))[0]
        a_line = self.lines("#va")[0]
        b_line = self.lines("#vb")[0]
        pb = self.attrs("#pb", ["cx", "cy"])[0]
        return dict(b=b, thd=thd, v1=v1, v2=v2, msg=self.text("#ortho"),
                    da=(a_line["dx"], a_line["dy"]), db=(b_line["dx"], b_line["dy"]),
                    b_line=b_line, pb=pb)

    def check_state(self, st, deg: int, upper: bool):
        """角 deg（b が上側なら upper）の状態として、表示と描画が数学どおりか。"""
        want = float(exact_dot(deg))
        # θ の表示（本文の行と、図の中の θ の値）
        self.assertEqual(st["thd"], deg, "θ の表示")
        self.assertIn(f"θ = {deg}°", self.svg_text("#fig"))
        # 画面の b：長さ 4（小数 2 桁の丸め 0.005 ずつ → 長さで 0.01 まで）
        self.assertLessEqual(abs(math.hypot(*st["b"]) - NB), 0.01, f"‖b‖ = 4 でない: {st['b']}")
        # 画面の b と a のなす角が θ（丸め 0.005/4 rad ≒ 0.07°、余裕を見て 0.2°）
        self.assertLessEqual(abs(angle_deg(A_VEC, st["b"]) - deg), 0.2, f"b の向き: {st['b']}")
        if 0 < deg < 180:
            self.assertEqual(st["b"][1] > 0, upper, "b が上下どちら側か")
        # ‖a‖‖b‖cosθ の表示：小数部は 2 桁の丸め → 0.006
        v1_dec = nums(st["v1"].split("≒")[-1])[0]
        self.assertLessEqual(abs(v1_dec - want), 0.006, f"‖a‖‖b‖cosθ: 画面 {st['v1']} / 計算 {want}")
        # a1b1 + a2b2 の表示：2 桁の丸め → 0.006。成分の式としても、画面の b から 3*b1 + 0*b2（b の丸め 3×0.005 + 0.005）
        self.assertLessEqual(abs(st["v2"] - want), 0.006, f"a1b1+a2b2: 画面 {st['v2']} / 計算 {want}")
        self.assertLessEqual(abs(st["v2"] - (A_VEC[0] * st["b"][0] + A_VEC[1] * st["b"][1])), 0.025, "成分の式")
        # 2 つの値が一致（小数の表示どうし）
        self.assertLessEqual(abs(v1_dec - st["v2"]), 0.011, "2 通りの内積が一致しない")
        # √ を含む正確な値が出ている角では、その値が正しい
        if "≒" in st["v1"]:
            self.assertEqual(sp.simplify(parse_surd(st["v1"].split("≒")[0]) - exact_dot(deg)), 0, f"正確な値: {st['v1']}")
        # メッセージ：90° で 0（直交）、それより小さいと正、大きいと負
        if deg == 90:
            self.assertEqual(st["msg"], "内積 = 0：直交")
            self.assertEqual(st["v2"], 0)
        elif deg < 90:
            self.assertIn("正", st["msg"]); self.assertNotIn("負", st["msg"]); self.assertGreater(st["v2"], 0)
        else:
            self.assertIn("負", st["msg"]); self.assertNotIn("正", st["msg"]); self.assertLess(st["v2"], 0)
        # 描いた矢印：a と b のなす角が θ、長さの比が ‖b‖/‖a‖ = 4/3（縮尺によらない）
        self.assertLessEqual(abs(angle_deg(st["da"], st["db"]) - deg), 0.1, "描いた a と b のなす角")
        self.assertLessEqual(abs(math.hypot(*st["db"]) / math.hypot(*st["da"]) - NB / NA), 0.005, "描いた長さの比")
        # 描いた b の向きが画面の b の成分と同じ、a は x 軸の正の向き
        self.assertLessEqual(abs(angle_deg(st["db"], st["b"])), 0.2, "描いた b と画面の b の向き")
        self.assertGreater(st["da"][0], 0); self.assertAlmostEqual(st["da"][1], 0, delta=1e-6)
        # 点 B は b の矢印の先
        self.assertClose([st["pb"]["cx"], st["pb"]["cy"]], [st["b_line"]["x2"], st["b_line"]["y2"]], 0.01, "点 B")
        # 扇形の弧：a の向きから始まり b の向きで終わり、原点を中心に θ の半分の向きを通る
        self.check_arc(st, deg)

    def check_arc(self, st, deg: int):
        if deg == 0:
            return
        o = (st["b_line"]["x1"], st["b_line"]["y1"])
        pts = self.page.locator("#arc").first.evaluate(
            """p => { const L = p.getTotalLength(); return [0, 0.5, 1].map(t => { const q = p.getPointAtLength(L * t); return [q.x, q.y]; }); }""")
        vecs = [(x - o[0], -(y - o[1])) for x, y in pts]
        r = math.hypot(*vecs[0])
        for v in vecs:
            self.assertLessEqual(abs(math.hypot(*v) - r), 0.5, "弧が原点中心の円の上にない")
        self.assertLessEqual(angle_deg(vecs[0], st["da"]), 0.5, "弧の始まりが a の向きでない")
        self.assertLessEqual(angle_deg(vecs[2], st["db"]), 0.5, "弧の終わりが b の向きでない")
        self.assertLessEqual(abs(angle_deg(vecs[1], st["da"]) - deg / 2), 0.5, "弧が θ の内側を通らない")
        self.assertLessEqual(abs(angle_deg(vecs[1], st["db"]) - deg / 2), 0.5, "弧が θ の内側を通らない")

    def drag_to(self, phi_deg: float, radius: float = 4.0):
        """b の先を、数学の角 phi_deg・半径 radius の位置へドラッグする（位置は描いた a の矢印を物差しにする）。"""
        a = self.lines("#va")[0]
        unit = math.hypot(a["dx"], a["dy"]) / NA
        ox, oy = a["x1"], a["y1"]
        b = self.lines("#vb")[0]
        start = self.svg_to_page("#fig", b["x2"], b["y2"])
        ph = math.radians(phi_deg)
        end = self.svg_to_page("#fig", ox + unit * radius * math.cos(ph), oy - unit * radius * math.sin(ph))
        self.drag(start, end)

    # ---- テスト ----
    def test_textbook_values(self):
        # テストが使う値そのものを確かめる：a = (3, 0) の長さは 3、45° で 6√2
        self.assertEqual(sp.sqrt(A_VEC[0] ** 2 + A_VEC[1] ** 2), NA)
        self.assertEqual(exact_dot(EX_DEG), EX_DOT)
        self.assertEqual(exact_dot(90), 0)

    def test_static_text(self):
        body = self.body_text()
        self.assertIn("なす角で内積の符号が変わる", body)
        self.assertRegex(body, r"θ が 90° を超えると内積が負になる（90° でちょうど 0）")
        self.assertIn(f"= ({A_VEC[0]}, {A_VEC[1]})", body)
        self.assertRegex(body, rf"‖\S+‖ = {NA}，‖\S+‖ = {NB}")
        self.assertIn(f"{NA}×{NB}×cos", body)
        self.assertIn("a1b1 + a2b2 =", body.replace("a 1", "a1"))

    def test_initial_state_is_the_textbook_example(self):
        st = self.state()
        self.check_state(st, EX_DEG, upper=True)
        # 本文の例の値 6√2 がそのまま出ている
        self.assertEqual(norm(st["v1"].split("≒")[0]).replace(" ", ""), "6√2")
        self.assertClose(st["b"], [2 * math.sqrt(2)] * 2, 0.006, "初期の b")

    def test_slider_many_angles(self):
        for deg in (0, 1, 10, 30, 44, 60, 75, 89, 90, 91, 105, 120, 135, 150, 165, 179, 180):
            self.set_range("#sl", deg)
            with self.subTest(deg=deg):
                self.check_state(self.state(), deg, upper=True)

    def test_exact_values_at_special_angles(self):
        # √ を含む正確な値が出る角：30°, 45°, 135°, 150°（教科書の値 6√2 と、その仲間）
        for deg in (30, 45, 135, 150):
            self.set_range("#sl", deg)
            st = self.state()
            with self.subTest(deg=deg):
                self.assertIn("≒", st["v1"])
                self.assertEqual(sp.simplify(parse_surd(st["v1"].split("≒")[0]) - exact_dot(deg)), 0)

    def test_drag_b_on_both_sides(self):
        # 下側（φ < 0）にドラッグしても、なす角は |φ|、内積は 12cos|φ|
        for phi, deg, upper in ((-120, 120, False), (-30, 30, False), (150, 150, True), (-170, 170, False), (20, 20, True)):
            self.drag_to(phi)
            with self.subTest(phi=phi):
                self.check_state(self.state(), deg, upper)

    def test_drag_inside_circle_keeps_length_4(self):
        # 円の内側・外側でドラッグを離しても、b の長さは 4 のまま
        for phi, rad in ((60, 2.0), (-100, 4.8)):
            self.drag_to(phi, rad)
            with self.subTest(phi=phi):
                self.check_state(self.state(), abs(phi), phi > 0)

    def test_drag_near_90_gives_zero(self):
        # 90° のすぐそば（88.5°・−91.5°）で離すと 90° になり、内積 0・直交
        for phi, upper in ((88.5, True), (-91.5, False)):
            self.drag_to(phi)
            with self.subTest(phi=phi):
                st = self.state()
                self.check_state(st, 90, upper)
                self.assertClose(st["b"], [0, 4 if upper else -4], 0.006, "90° の b")


if __name__ == "__main__":
    unittest.main()
