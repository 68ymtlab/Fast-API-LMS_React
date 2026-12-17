"""テンプレートで描く図（SVG）。数値は計算エンジンの結果、描画はこのコードがする（モデルは図の中身を決めない）。

題材と版（variant）:
  solve_lines  … 2元の連立1次方程式を2本の直線で（解が1つ／解なし／無数）
      minimal  : 2本の直線と解の点。ラベルは線のそばに直接書く（凡例を使わない）
      contrast : 解1つ・解なし・無数の3つを並べ、今の場合だけを濃く描く
      linked   : 拡大係数行列の各行と直線を同じ色で結ぶ（式と図を対応させる）
      steps    : 掃き出しの各段の直線を順に並べる（行基本変形 Ⅰ で交点は動かない）
  eigen        … 2×2 行列の固有ベクトル（x と Ax）
      minimal  : ふつうのベクトル1つと、固有ベクトルを並べる
      sweep    : 8方向の x と Ax をまとめて描き、固有ベクトルの方向だけ向きがそろう
      sequence : x を少しずつ回した4コマ。x と Ax のなす角が小さくなり、固有ベクトルで 0 になる
      linked   : 固有方程式の解 λ と、図の方向を同じ色で結ぶ
  linmap       … 2×2 行列の1次変換と行列式
      minimal  : 単位正方形 → 平行四辺形（面積の倍率が |det A|）
      grid     : 平面の格子全体の変形
      det_cases: det > 0・det < 0（向きが裏返る）・det = 0（つぶれる）を並べる
      linked   : 行列の列と、Ae₁・Ae₂ の矢印を同じ色で結ぶ

色は Okabe–Ito の配色（色覚の違いがあっても見分けやすい）。文字は <text> のまま（拡大しても読める、読み上げられる）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction

# Okabe–Ito
BLUE = "#0072B2"
VERM = "#D55E00"
GREEN = "#009E73"
GRAY = "#7a7a7a"
LIGHT = "#d9d9d9"
INK = "#222222"
FONT = "'Hiragino Sans','Noto Sans CJK JP','Yu Gothic',sans-serif"


def _f(x) -> float:
    return float(Fraction(str(x))) if not isinstance(x, (int, float)) else float(x)


def _num(x) -> str:
    """表示用の数（整数なら整数、分数なら a/b）。"""
    fr = Fraction(str(x)).limit_denominator(1000) if not isinstance(x, Fraction) else x
    if fr.denominator == 1:
        return str(fr.numerator).replace("-", "−")
    return f"{fr.numerator}/{fr.denominator}".replace("-", "−")


# ---------------------------------------------------------------------------
# SVG の部品
# ---------------------------------------------------------------------------

@dataclass
class Panel:
    """数学の座標（x, y）を SVG の画素に写す1枚の図。"""
    x0: float
    y0: float
    w: float
    h: float
    lim: float = 4.0
    items: list[str] = field(default_factory=list)

    def px(self, x: float, y: float) -> tuple[float, float]:
        s = min(self.w, self.h) / (2 * self.lim)
        return (self.x0 + self.w / 2 + x * s, self.y0 + self.h / 2 - y * s)

    def axes(self, color: str = "#c8c8c8"):
        a1, a2 = self.px(-self.lim, 0), self.px(self.lim, 0)
        b1, b2 = self.px(0, -self.lim), self.px(0, self.lim)
        self.items.append(f'<line x1="{a1[0]:.1f}" y1="{a1[1]:.1f}" x2="{a2[0]:.1f}" y2="{a2[1]:.1f}" stroke="{color}" stroke-width="1"/>')
        self.items.append(f'<line x1="{b1[0]:.1f}" y1="{b1[1]:.1f}" x2="{b2[0]:.1f}" y2="{b2[1]:.1f}" stroke="{color}" stroke-width="1"/>')

    def line(self, p, q, color=INK, width=2.0, dash=None, opacity=1.0):
        a, b = self.px(*p), self.px(*q)
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.items.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" stroke="{color}" '
                          f'stroke-width="{width}"{d} stroke-opacity="{opacity}" stroke-linecap="round"/>')

    def arrow(self, v, color=INK, width=2.4, start=(0.0, 0.0), dash=None, opacity=1.0):
        tip = (start[0] + v[0], start[1] + v[1])
        a, b = self.px(*start), self.px(*tip)
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-6:
            return
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        head = min(10.0, L * 0.45)
        base = (b[0] - ux * head, b[1] - uy * head)
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.items.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{base[0]:.1f}" y2="{base[1]:.1f}" stroke="{color}" '
                          f'stroke-width="{width}"{d} stroke-opacity="{opacity}"/>')
        px_, py_ = -uy * head * 0.45, ux * head * 0.45
        pts = f"{b[0]:.1f},{b[1]:.1f} {base[0] + px_:.1f},{base[1] + py_:.1f} {base[0] - px_:.1f},{base[1] - py_:.1f}"
        self.items.append(f'<polygon points="{pts}" fill="{color}" fill-opacity="{opacity}"/>')

    def poly(self, pts, fill, stroke=None, opacity=0.2, width=1.5):
        s = " ".join(f"{self.px(*p)[0]:.1f},{self.px(*p)[1]:.1f}" for p in pts)
        st = f' stroke="{stroke}" stroke-width="{width}"' if stroke else ""
        self.items.append(f'<polygon points="{s}" fill="{fill}" fill-opacity="{opacity}"{st}/>')

    def dot(self, p, color=INK, r=4.0):
        a = self.px(*p)
        self.items.append(f'<circle cx="{a[0]:.1f}" cy="{a[1]:.1f}" r="{r}" fill="{color}"/>')

    def text(self, p, s, color=INK, size=13, anchor="start", weight="normal", dx=0.0, dy=0.0):
        a = self.px(*p)
        # 白い縁取り（paint-order）で、線の上に重なっても読めるようにする
        self.items.append(f'<text x="{a[0] + dx:.1f}" y="{a[1] + dy:.1f}" fill="{color}" font-size="{size}" '
                          f'text-anchor="{anchor}" font-weight="{weight}" font-family="{FONT}" '
                          f'stroke="#ffffff" stroke-width="3.5" stroke-linejoin="round" paint-order="stroke">{_esc(s)}</text>')

    def raw_text(self, x, y, s, color=INK, size=13, anchor="start", weight="normal"):
        self.items.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" font-size="{size}" text-anchor="{anchor}" '
                          f'font-weight="{weight}" font-family="{FONT}">{_esc(s)}</text>')

    def clip_line(self, a, b, c, color, width=2.4, dash=None, opacity=1.0):
        """直線 ax + by = c を、この図の範囲に切り取って描く。両端（画素ではなく数学の座標）を返す。"""
        L = self.lim
        pts = []
        if abs(b) > 1e-12:
            for x in (-L, L):
                y = (c - a * x) / b
                if -L <= y <= L:
                    pts.append((x, y))
        if abs(a) > 1e-12:
            for y in (-L, L):
                x = (c - b * y) / a
                if -L <= x <= L:
                    pts.append((x, y))
        pts = sorted(set((round(p[0], 6), round(p[1], 6)) for p in pts))
        if len(pts) >= 2:
            self.line(pts[0], pts[-1], color, width, dash, opacity)
            return pts[0], pts[-1]
        return None


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg(width: int, height: int, body: list[str], title: str = "") -> str:
    t = f"<title>{_esc(title)}</title>" if title else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="{_esc(title)}">{t}<rect width="100%" height="100%" fill="#ffffff"/>' + "".join(body) + "</svg>")


def _panel_title(items: list, x: float, y: float, s: str, color=INK, size=13, weight="bold"):
    items.append(f'<text x="{x:.1f}" y="{y:.1f}" fill="{color}" font-size="{size}" text-anchor="middle" '
                 f'font-weight="{weight}" font-family="{FONT}">{_esc(s)}</text>')


# ---------------------------------------------------------------------------
# 連立1次方程式（2元）
# ---------------------------------------------------------------------------

def eq_text(a, b, c) -> str:
    def term(k, v, first):
        k = Fraction(str(k))
        if k == 0:
            return ""
        sign = ("−" if k < 0 else "") if first else (" − " if k < 0 else " + ")
        mag = "" if abs(k) == 1 else _num(abs(k))
        return f"{sign}{mag}{v}"
    if Fraction(str(a)) == 0 and Fraction(str(b)) == 0:
        return f"0x + 0y = {_num(c)}"  # 図のメッセージ（0x + 0y = c を満たす点はない）と同じ書き方
    tx = term(a, "x", True)
    left = (tx + term(b, "y", tx == "")).strip()
    return f"{left} = {_num(c)}"


def _label_on_line(p: Panel, ends, s, color, side=1, away=None, t=None):
    """直線のラベルを、線の端の近くに直接置く（凡例を使わない：空間的近接）。
    away（交点など）があれば、そこから遠い方の端に置く。図の右端に近いときは右寄せにして切れないようにする。"""
    (x1, y1), (x2, y2) = ends
    if t is None:
        t = 0.82
        if away is not None:
            d1 = math.hypot(x1 - away[0], y1 - away[1])
            d2 = math.hypot(x2 - away[0], y2 - away[1])
            t = 0.18 if d1 > d2 else 0.82
    x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
    right = x > p.lim * 0.2
    p.text((x, y), s, color=color, size=12, anchor="end" if right else "start", dx=-8 if right else 8,
           dy=-6 * side, weight="bold")


SOLVE_CASE_JA = {"unique": "解が1つ（交わる）", "none": "解なし（平行）", "infinite": "解が無数（重なる）"}


def solve_lines(eqs, case: str, solution=None, variant: str = "minimal", rows_after=None) -> dict:
    """eqs = [(a1, b1, c1), (a2, b2, c2)]。case は unique / none / infinite。solution は (x, y)。
    rows_after は steps / linked 用：掃き出し後の拡大係数行列の行 [(a, b, c), ...]。"""
    e1, e2 = [tuple(_f(v) for v in e) for e in eqs]
    sol = tuple(_f(v) for v in solution) if solution else None
    lim = 4.0
    if sol:
        lim = max(4.0, math.ceil(max(abs(sol[0]), abs(sol[1])) + 1.5))
    cap_case = SOLVE_CASE_JA[case]

    if variant == "minimal":
        W, H = 360, 330
        p = Panel(10, 34, 340, 290, lim)
        p.axes()
        k1 = p.clip_line(*e1, BLUE, 2.6)
        k2 = p.clip_line(*e2, VERM, 2.6, dash="7 5")  # 色だけに頼らず線種も変える
        if case == "unique" and sol:
            if k1:
                _label_on_line(p, k1, eq_text(*eqs[0]), BLUE, 1, away=sol)
            if k2:
                _label_on_line(p, k2, eq_text(*eqs[1]), VERM, 1, away=sol)
            p.dot(sol, INK, 5)
            p.text(sol, f"({_num(solution[0])}, {_num(solution[1])})", size=13, dx=10, dy=4, weight="bold")
        else:  # 平行・重なる：2本のラベルを反対の端に置いて重ならないようにする
            if k1:
                _label_on_line(p, k1, eq_text(*eqs[0]), BLUE, -1, t=0.2)
            if k2:
                _label_on_line(p, k2, eq_text(*eqs[1]), VERM, 1, t=0.8)
        items = []
        _panel_title(items, W / 2, 22, cap_case)
        body = items + p.items
        alt = f"2本の直線 {eq_text(*eqs[0])} と {eq_text(*eqs[1])}。{cap_case}。"
        return _fig("solve_lines", variant, svg(W, H, body, alt), alt, alt)

    if variant == "contrast":
        W, H = 690, 300
        samples = {"unique": [(1, 1, 3), (1, -1, 1)], "none": [(1, 1, 1), (2, 2, 3)], "infinite": [(1, 1, 1), (2, 2, 2)]}
        samples[case] = [tuple(e) for e in eqs]
        body = []
        for i, k in enumerate(["unique", "none", "infinite"]):
            cur = k == case
            p = Panel(10 + i * 228, 40, 216, 216, 4.0 if not (cur and sol) else lim)
            p.axes()
            op = 1.0 if cur else 0.28
            a, b = samples[k]
            fa, fb = tuple(_f(v) for v in a), tuple(_f(v) for v in b)
            p.clip_line(*fa, BLUE, 2.6 if cur else 2, opacity=op)
            p.clip_line(*fb, VERM, 2.6 if cur else 2, dash="7 5", opacity=op)
            if k == "unique":
                s = sol if (cur and sol) else (2.0, 1.0)
                p.dot(s, INK if cur else GRAY, 4.5 if cur else 3.5)
            if cur:
                body.append(f'<rect x="{p.x0 - 4}" y="{p.y0 - 30}" width="{p.w + 8}" height="{p.h + 34}" rx="8" '
                            f'fill="none" stroke="{INK}" stroke-width="1.6"/>')
            _panel_title(body, p.x0 + p.w / 2, 30, SOLVE_CASE_JA[k] + ("（この問題）" if cur else ""),
                         INK if cur else GRAY, 12, "bold" if cur else "normal")
            # 図の形と、掃き出しの結果（0 = 0 や 0 = 1）を図の中で結ぶ（Oktaç 2018 で報告された読み取りの難しさ）
            meaning = {"unique": "交点 ＝ ただ1つの解", "none": "消去すると 0 = (0でない数)", "infinite": "消去すると 0 = 0"}[k]
            body.append(f'<text x="{p.x0 + p.w / 2:.0f}" y="{p.y0 + p.h + 22:.0f}" fill="{INK if cur else GRAY}" font-size="12" '
                        f'text-anchor="middle" font-family="{FONT}">{_esc(meaning)}</text>')
            body += p.items
        alt = f"解が1つ・解なし・無数の3つの場合を並べた図。この問題は「{cap_case}」。"
        return _fig("solve_lines", variant, svg(W, H, body, alt), alt, alt)

    if variant == "linked":
        W, H = 640, 320
        p = Panel(300, 20, 330, 290, lim)
        p.axes()
        k1 = p.clip_line(*e1, BLUE, 2.6)
        k2 = p.clip_line(*e2, VERM, 2.6, dash="7 5")  # 色だけに頼らず線種も変える
        if case == "unique" and sol:
            p.dot(sol, INK, 5)
            p.text(sol, f"({_num(solution[0])}, {_num(solution[1])})", size=13, dx=9, dy=18, weight="bold")
        body = [f'<text x="20" y="40" font-size="13" fill="{INK}" font-family="{FONT}" font-weight="bold">拡大係数行列の各行 ＝ 1本の直線</text>']
        rows = [eqs[0], eqs[1]]
        for i, (r, col) in enumerate(zip(rows, [BLUE, VERM])):
            y = 82 + i * 36
            body.append(f'<rect x="20" y="{y - 22}" width="250" height="30" rx="6" fill="{col}" fill-opacity="0.10" stroke="{col}"/>')
            body.append(f'<text x="32" y="{y - 2}" font-size="15" fill="{col}" font-family="{FONT}" font-weight="bold">'
                        f'( {_num(r[0])}   {_num(r[1])} | {_num(r[2])} )</text>')
            body.append(f'<text x="160" y="{y - 2}" font-size="13" fill="{col}" font-family="{FONT}">{_esc(eq_text(*r))}</text>')
        if rows_after:
            last = rows_after[-1]
            body.append(f'<text x="20" y="190" font-size="12" fill="{GRAY}" font-family="{FONT}">掃き出したあとの2行目</text>')
            body.append(f'<text x="20" y="214" font-size="15" fill="{INK}" font-family="{FONT}" font-weight="bold">'
                        f'( {_num(last[0])}   {_num(last[1])} | {_num(last[2])} )</text>')
            msg = {"none": f"0x + 0y = {_num(last[2])} は成り立たない → 平行",
                   "infinite": "0 = 0 → 2本は同じ直線", "unique": "y が1つに決まる → 交わる"}[case]
            body.append(f'<text x="20" y="240" font-size="12" fill="{INK}" font-family="{FONT}">{_esc(msg)}</text>')
        body += p.items
        alt = f"拡大係数行列の各行と直線を同じ色で対応させた図。{cap_case}。"
        return _fig("solve_lines", variant, svg(W, H, body, alt), alt, alt)

    if variant == "steps":
        seq = [("もとの式", eqs)]
        if rows_after:
            seq.append(("掃き出したあと", rows_after))
        n = len(seq)
        W, H = 20 + n * 300, 350
        body = []
        for i, (title, rs) in enumerate(seq):
            p = Panel(10 + i * 300, 40, 290, 280, lim)
            p.axes()
            for r, col, dash in zip(rs, [BLUE, VERM], [None, "7 5"]):
                fr = tuple(_f(v) for v in r)
                if abs(fr[0]) < 1e-12 and abs(fr[1]) < 1e-12:
                    p.text((0, -lim + 0.6), f"0x + 0y = {_num(r[2])}" + ("（成り立たない）" if abs(fr[2]) > 1e-12 else "（どんな点でも成り立つ）"),
                           col, 12, "middle", "bold")
                    continue
                k = p.clip_line(*fr, col, 2.6, dash)
                if k:
                    _label_on_line(p, k, eq_text(*r), col, 1, away=sol if (case == "unique" and sol) else None)
            if case == "unique" and sol:
                p.dot(sol, INK, 5)
            _panel_title(body, p.x0 + p.w / 2, 28, f"{'①②'[i] if i < 2 else ''} {title}")
            body += p.items
        if n > 1:
            body.append(f'<text x="{W / 2:.0f}" y="{H - 4}" font-size="12" fill="{GRAY}" text-anchor="middle" '
                        f'font-family="{FONT}">行基本変形 Ⅰ では、直線は変わっても交点（解）は変わらない</text>')
        alt = f"掃き出しの前後の直線を並べた図。{cap_case}。"
        return _fig("solve_lines", variant, svg(W, H, body, alt), alt, alt)
    raise ValueError(variant)


# ---------------------------------------------------------------------------
# 固有ベクトル（2×2、実数の固有値）
# ---------------------------------------------------------------------------

def _mat(A):
    return [[_f(x) for x in row] for row in A]


def _apply(A, v):
    return (A[0][0] * v[0] + A[0][1] * v[1], A[1][0] * v[0] + A[1][1] * v[1])


def _unit(v, r=1.0):
    n = math.hypot(*v)
    return (v[0] / n * r, v[1] / n * r)


def eigen(A, eigs, variant: str = "minimal") -> dict:
    """A は 2×2、eigs = [(λ, (vx, vy)), ...]（計算エンジンの結果）。"""
    M = _mat(A)
    ev = [(_f(l), (_f(v[0]), _f(v[1]))) for l, v in eigs]
    a_txt = f"A = ({_num(A[0][0])} {_num(A[0][1])} / {_num(A[1][0])} {_num(A[1][1])})"
    cols = [BLUE, VERM]
    # いちばん伸びる方向でも枠に収まるように、x の長さ r0 を決める（矢印が中心に固まらないように）
    lim = 4.0
    stretch = max(math.hypot(*_apply(M, (math.cos(t), math.sin(t)))) for t in [k * math.pi / 90 for k in range(180)])
    stretch = max([stretch] + [abs(l) for l, _ in ev] + [1.0])
    r0 = 0.82 * lim / stretch

    def eig_panel(p: Panel, labels=True):
        for (lam, v), c in zip(ev, cols):
            u = _unit(v, r0)
            p.line((-u[0] * lim, -u[1] * lim), (u[0] * lim, u[1] * lim), c, 1, opacity=0.35)
            p.arrow((lam * u[0], lam * u[1]), c, 2.0, dash="5 4")
            p.arrow(u, c, 3.0)
            if labels:
                tip = (lam * u[0], lam * u[1])
                left = tip[0] < 0
                p.text(u, "x", c, 13, anchor="end" if u[0] < 0 else "start", dx=-8 if u[0] < 0 else 8,
                       dy=14 if u[1] < 0 else -2, weight="bold")
                p.text(tip, f"Ax = {_num(lam) + 'x' if lam not in (1, -1) else ('x' if lam == 1 else '−x')}",
                       c, 13, anchor="end" if left else "start", dx=-8 if left else 8, dy=-6, weight="bold")

    if variant == "minimal":
        W, H = 620, 330
        body = []
        p1 = Panel(10, 46, 290, 280, lim)
        p1.axes()
        x = (r0, 0.0)
        ax_ = _apply(M, x)
        p1.arrow(ax_, GRAY, 2.0, dash="5 4")
        p1.arrow(x, INK, 3.0)
        p1.text(x, "x", INK, 13, dx=4, dy=16, weight="bold")
        p1.text(ax_, "Ax", GRAY, 13, dx=6, dy=-4, weight="bold")
        _panel_title(body, 155, 22, "ふつうのベクトル")
        _panel_title(body, 155, 40, "Ax は向きが変わる", GRAY, 12, "normal")
        p2 = Panel(320, 46, 290, 280, lim)
        p2.axes()
        eig_panel(p2)
        _panel_title(body, 465, 22, "固有ベクトル")
        _panel_title(body, 465, 40, "向きが変わらず λ 倍（λ = " + ", ".join(_num(l) for l, _ in ev) + "）", GRAY, 12, "normal")
        body += p1.items + p2.items
        alt = f"{a_txt}。ふつうのベクトルは Ax で向きが変わるが、固有ベクトルは向きが変わらず λ 倍になる。"
        return _fig("eigen", variant, svg(W, H, body, alt), alt, alt)

    if variant == "sweep":
        W, H = 360, 360
        p = Panel(10, 40, 340, 310, lim)
        p.axes()
        for k in range(8):
            t = math.pi * k / 8
            x = (math.cos(t) * r0, math.sin(t) * r0)
            p.arrow(_apply(M, x), LIGHT, 1.4, dash="4 3")
            p.arrow(x, "#b0b0b0", 1.6)
        eig_panel(p, labels=True)
        body = []
        _panel_title(body, W / 2, 22, f"{a_txt}：いろいろな x（灰）と Ax（点線）")
        _panel_title(body, W / 2, 38, "色の方向だけ、x と Ax が同じ直線の上にある", GRAY, 12, "normal")
        body += p.items
        alt = f"{a_txt}。いろいろな方向の x と Ax を描くと、固有ベクトルの方向だけ x と Ax が同じ直線上にある。"
        return _fig("eigen", variant, svg(W, H, body, alt), alt, alt)

    if variant == "sequence":
        lam, v = ev[0]
        t_e = math.atan2(v[1], v[0])
        angles = [t_e - 1.2, t_e - 0.7, t_e - 0.3, t_e]
        # この版は1コマが小さいので、4コマの中でいちばん長い Ax が枠に収まる大きさにそろえる
        longest = max(math.hypot(*_apply(M, (math.cos(t), math.sin(t)))) for t in angles)
        r0 = 0.85 * lim / max(longest, 1.0)
        W, H = 20 + 4 * 190, 250
        body = []
        for i, t in enumerate(angles):
            p = Panel(10 + i * 190, 46, 180, 180, lim)
            p.axes()
            x = (math.cos(t) * r0, math.sin(t) * r0)
            ax_ = _apply(M, x)
            last = i == 3
            col = cols[0] if last else INK
            p.arrow(ax_, col if last else GRAY, 2.0, dash="5 4")
            p.arrow(x, col, 3.0)
            ang = abs(math.degrees(math.atan2(x[0] * ax_[1] - x[1] * ax_[0], x[0] * ax_[0] + x[1] * ax_[1])))
            _panel_title(body, p.x0 + p.w / 2, 24, f"{'①②③④'[i]} x と Ax の角 {ang:.0f}°", col if last else INK, 12)
            if last:
                _panel_title(body, p.x0 + p.w / 2, 40, f"固有ベクトル（Ax = {_num(lam)}x）", col, 12)
            body += p.items
        alt = f"{a_txt}。x を少しずつ回すと、x と Ax のなす角が小さくなり、固有ベクトルの方向で 0° になる。"
        return _fig("eigen", variant, svg(W, H, body, alt), alt, alt)

    if variant == "linked":
        W, H = 640, 330
        body = [f'<text x="20" y="40" font-size="13" fill="{INK}" font-family="{FONT}" font-weight="bold">固有方程式 |A − λE| = 0 の解</text>']
        for i, ((lam, v), c) in enumerate(zip(ev, cols)):
            y = 84 + i * 64
            body.append(f'<rect x="20" y="{y - 24}" width="250" height="52" rx="6" fill="{c}" fill-opacity="0.10" stroke="{c}"/>')
            body.append(f'<text x="32" y="{y - 3}" font-size="15" fill="{c}" font-family="{FONT}" font-weight="bold">λ = {_num(lam)}</text>')
            body.append(f'<text x="32" y="{y + 18}" font-size="13" fill="{c}" font-family="{FONT}">固有ベクトル x = t({_num(eigs[i][1][0])}, {_num(eigs[i][1][1])})</text>')
        body.append(f'<text x="20" y="232" font-size="12" fill="{GRAY}" font-family="{FONT}">図の同じ色の方向：Ax = λx（向きはそのまま、長さが λ 倍）</text>')
        p = Panel(300, 20, 330, 300, lim)
        p.axes()
        eig_panel(p)
        body += p.items
        alt = f"{a_txt}。固有方程式の解 λ と固有ベクトルを、図の方向と同じ色で対応させた図。"
        return _fig("eigen", variant, svg(W, H, body, alt), alt, alt)
    raise ValueError(variant)


# ---------------------------------------------------------------------------
# 1次変換と行列式（2×2）
# ---------------------------------------------------------------------------

def _det(M):
    return M[0][0] * M[1][1] - M[0][1] * M[1][0]


def _square_panel(p: Panel, M, label=True, show_F=False):
    sq = [(0, 0), (1, 0), (1, 1), (0, 1)]
    img = [_apply(M, q) for q in sq]
    p.poly(sq, LIGHT, GRAY, 0.9, 1.2)
    d = _det(M)
    p.poly(img, BLUE if d >= 0 else VERM, BLUE if d >= 0 else VERM, 0.16, 1.8)
    p.arrow((1, 0), GRAY, 1.8)
    p.arrow((0, 1), GRAY, 1.8)
    p.arrow(_apply(M, (1, 0)), BLUE, 2.8)
    p.arrow(_apply(M, (0, 1)), GREEN, 2.8)
    if label:
        p.text((1, 0), "e₁", GRAY, 12, dx=2, dy=16)
        p.text((0, 1), "e₂", GRAY, 12, dx=-18, dy=0)
        p.text(_apply(M, (1, 0)), "Ae₁", BLUE, 13, dx=5, dy=4, weight="bold")
        p.text(_apply(M, (0, 1)), "Ae₂", GREEN, 13, dx=5, dy=-4, weight="bold")
    if show_F:
        # 左右非対称な「F」を正方形の中に描き、変換後の形で向き（裏返るか）を見せる（Mauntel ら 2024 の設計）
        strokes = [[(0.3, 0.15), (0.3, 0.85), (0.72, 0.85)], [(0.3, 0.5), (0.62, 0.5)]]
        col = BLUE if d > 0 else (VERM if d < 0 else GRAY)
        for st in strokes:
            for a_, b_ in zip(st, st[1:]):
                p.line(a_, b_, GRAY, 2.2)
                p.line(_apply(M, a_), _apply(M, b_), col, 2.6)


def linmap(A, variant: str = "minimal") -> dict:
    M = _mat(A)
    d = _det(M)
    a_txt = f"A = ({_num(A[0][0])} {_num(A[0][1])} / {_num(A[1][0])} {_num(A[1][1])})"
    pts = [_apply(M, q) for q in [(1, 0), (0, 1), (1, 1)]]
    lim = max(2.5, math.ceil(max(max(abs(x), abs(y)) for x, y in pts) + 0.8))

    if variant == "minimal":
        W, H = 360, 360
        p = Panel(10, 50, 340, 300, lim)
        p.axes()
        _square_panel(p, M, show_F=True)
        c = _apply(M, (1, 1))  # 平行四辺形の外側の角に置く（中の F の字と重ならないように）
        p.text(c, f"面積 {_num(abs(Fraction(str(d)).limit_denominator(1000)))}", BLUE, 13, "start", "bold", dx=8, dy=4)
        body = []
        # |A| = 0 なら平行四辺形にはならない（線分か点につぶれる）。決まった言い方は、計算した |A| に合わせる
        _panel_title(body, W / 2, 22, f"{a_txt}：正方形（面積 1）→ " + ("平行四辺形" if d != 0 else "線分か点（つぶれる）"))
        _panel_title(body, W / 2, 40, f"面積の倍率 = |det A| = {_num(abs(d))}", GRAY, 12, "normal")
        body += p.items
        alt = (f"{a_txt}。単位正方形が平行四辺形に移り、面積は |det A| = {_num(abs(d))} 倍になる。" if d != 0
               else f"{a_txt}。|det A| = 0 なので、単位正方形はつぶれて線分か点に移り、面積は 0 になる。")
        return _fig("linmap", variant, svg(W, H, body, alt), alt, alt)

    if variant == "grid":
        W, H = 620, 330
        body = []
        for i, (title, T) in enumerate([("変換の前", [[1, 0], [0, 1]]), (f"A をかけたあと（{a_txt}）", M)]):
            p = Panel(10 + i * 305, 40, 290, 280, lim + 1)
            body.append(f'<clipPath id="gclip{i}"><rect x="{p.x0}" y="{p.y0}" width="{p.w}" height="{p.h}"/></clipPath>')
            for k in range(-4, 5):
                for (s, e) in [((k, -4), (k, 4)), ((-4, k), (4, k))]:
                    p.line(_apply(T, s), _apply(T, e), "#c9d6e6" if i else "#e3e3e3", 1)
            p.axes("#b0b0b0")
            p.arrow(_apply(T, (1, 0)), BLUE, 2.8)
            p.arrow(_apply(T, (0, 1)), GREEN, 2.8)
            p.poly([_apply(T, q) for q in [(0, 0), (1, 0), (1, 1), (0, 1)]], BLUE, None, 0.18)
            _panel_title(body, p.x0 + p.w / 2, 26, title)
            body.append(f'<g clip-path="url(#gclip{i})">' + "".join(p.items) + "</g>")
        alt = f"{a_txt}。平面の格子全体が、A によって平行四辺形の格子に変形する。"
        return _fig("linmap", variant, svg(W, H, body, alt), alt, alt)

    if variant == "det_cases":
        cases = [("det > 0（向きはそのまま）", [[2, 1], [1, 2]]), ("det < 0（向きが裏返る）", [[1, 2], [2, 1]]),
                 ("det = 0（つぶれて線になる）", [[1, 2], [2, 4]])]
        cur = 0 if d > 0 else (1 if d < 0 else 2)
        cases[cur] = (cases[cur][0], M)
        W, H = 20 + 3 * 260, 330
        body = []
        for i, (title, T) in enumerate(cases):
            Tm = _mat(T)
            # コマごとに縮尺を合わせる（同じ縮尺だと図形が小さくなり、F の字が読めなかった）。面積は各コマに数で書く
            pts_i = [_apply(Tm, q) for q in [(1, 0), (0, 1), (1, 1)]]
            clim = max(1.6, max(max(abs(x), abs(y)) for x, y in pts_i) * 1.15)
            p = Panel(10 + i * 260, 56, 250, 260, clim)
            p.axes()
            _square_panel(p, Tm, label=False, show_F=True)
            if i == cur:
                body.append(f'<rect x="{p.x0 - 4}" y="12" width="{p.w + 8}" height="{p.h + 46}" rx="8" fill="none" stroke="{INK}" stroke-width="1.6"/>')
            _panel_title(body, p.x0 + p.w / 2, 32, title + ("（この行列）" if i == cur else ""), INK if i == cur else GRAY,
                         12, "bold" if i == cur else "normal")
            _panel_title(body, p.x0 + p.w / 2, 48, f"det = {_num(_det(Tm))}", INK if i == cur else GRAY, 12, "normal")
            body += p.items
        alt = f"行列式の符号の3つの場合を並べた図。{a_txt} は det = {_num(d)}。"
        return _fig("linmap", variant, svg(W, H, body, alt), alt, alt)

    if variant == "linked":
        W, H = 620, 340
        body = [f'<text x="20" y="40" font-size="13" fill="{INK}" font-family="{FONT}" font-weight="bold">行列の列 ＝ e₁, e₂ の行き先</text>']
        x0, y0 = 40, 110
        body.append(f'<text x="{x0}" y="{y0}" font-size="28" fill="{INK}" font-family="{FONT}">A = (</text>')
        body.append(f'<text x="{x0 + 86}" y="{y0 - 14}" font-size="22" fill="{BLUE}" font-family="{FONT}" font-weight="bold">{_num(A[0][0])}</text>')
        body.append(f'<text x="{x0 + 86}" y="{y0 + 16}" font-size="22" fill="{BLUE}" font-family="{FONT}" font-weight="bold">{_num(A[1][0])}</text>')
        body.append(f'<text x="{x0 + 126}" y="{y0 - 14}" font-size="22" fill="{GREEN}" font-family="{FONT}" font-weight="bold">{_num(A[0][1])}</text>')
        body.append(f'<text x="{x0 + 126}" y="{y0 + 16}" font-size="22" fill="{GREEN}" font-family="{FONT}" font-weight="bold">{_num(A[1][1])}</text>')
        body.append(f'<text x="{x0 + 160}" y="{y0}" font-size="28" fill="{INK}" font-family="{FONT}">)</text>')
        body.append(f'<text x="{x0 + 76}" y="{y0 + 54}" font-size="13" fill="{BLUE}" font-family="{FONT}">1列目 = Ae₁</text>')
        body.append(f'<text x="{x0 + 76}" y="{y0 + 76}" font-size="13" fill="{GREEN}" font-family="{FONT}">2列目 = Ae₂</text>')
        body.append(f'<text x="20" y="250" font-size="12" fill="{GRAY}" font-family="{FONT}">面積の倍率 |det A| = {_esc(_num(abs(d)))}</text>')
        p = Panel(280, 20, 330, 310, lim)
        p.axes()
        _square_panel(p, M)
        body += p.items
        alt = f"{a_txt}。行列の1列目・2列目が、e₁・e₂ の行き先 Ae₁・Ae₂ と同じ色で対応している。"
        return _fig("linmap", variant, svg(W, H, body, alt), alt, alt)
    raise ValueError(variant)


VARIANTS = {"solve_lines": ["minimal", "contrast", "linked", "steps"],
            "eigen": ["minimal", "sweep", "sequence", "linked"],
            "linmap": ["minimal", "grid", "det_cases", "linked"]}


def _fig(template, variant, svg_text, caption, alt) -> dict:
    return {"template": template, "variant": variant, "svg": svg_text, "caption": caption, "alt": alt}
