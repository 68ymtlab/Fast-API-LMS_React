#!/usr/bin/env python3
"""テンプレートで描く図の版（variant）を、教科書の例題の数値で並べた一覧ページを作る（デザインの比較・補足図の確認用）。

数値はすべて計算エンジン（sympy）で計算し、その結果から core/v2/figtemplates.py が SVG を描く。
  uv run --python 3.12 --with-requirements tutor/requirements.txt python tutor/scripts/figure_gallery.py OUT_DIR
題材ごとに1つの HTML（solve_lines.html / eigen.html / linmap.html）を書く。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.engine import compute_direct  # noqa: E402
from calc.schema import ExtractedProblem as EP  # noqa: E402
from v2 import figtemplates as FT  # noqa: E402

# 版ごとの狙い（デザインの考え方）。根拠の文献は reports/図のデザインの根拠.md
NOTES = json.loads((Path(__file__).with_name("figure_gallery_notes.json")).read_text(encoding="utf-8")) \
    if Path(__file__).with_name("figure_gallery_notes.json").exists() else {}


def solve_data(ab):
    r = compute_direct(EP(operation="solve", matrices={"Ab": ab}))
    sol = r.structured.get("solution") or {}
    case = {"unique": "unique", "none": "none", "infinite": "infinite"}[sol.get("type")]
    after = [m for m in (s.after for s in r.steps) if m][-1] if r.steps else None
    rows = [tuple(row) for row in ab]
    return rows, case, (tuple(sol["particular"]) if case == "unique" else None), [tuple(x) for x in after] if after else None


def eigen_data(A):
    r = compute_direct(EP(operation="eigen", matrices={"A": A}))
    st = r.structured
    eigs = []
    for lam, vecs in sorted(st["eigenvectors"].items(), key=lambda kv: -float(kv[0])):
        eigs.append((lam, tuple(vecs[0])))
    return eigs


def page(title: str, intro: str, figs: list[tuple[str, dict, str]]) -> str:
    cards = []
    for label, fig, sub in figs:
        note = NOTES.get(f"{fig['template']}.{fig['variant']}", {})
        aim = note.get("aim", "")
        basis = note.get("basis", "")
        risk = note.get("risk", "")
        rows = "".join(f'<div class="kv"><span class="k">{k}</span><span>{v}</span></div>'
                       for k, v in (("ねらい", aim), ("根拠", basis), ("注意", risk)) if v)
        import re as _re
        w = int(_re.search(r'width="(\d+)"', fig["svg"]).group(1))
        cls = "card wide" if w > 420 else "card"
        cards.append(f'<div class="{cls}"><h3>{label} <code>{fig["variant"]}</code></h3>'
                     f'<p class="sub">{sub}</p><div class="fig">{fig["svg"]}</div>{rows}</div>')
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><title>{title}</title><style>
body{{margin:0;font-family:var(--font-sans,system-ui,sans-serif);background:var(--background,#fff);color:var(--foreground,#171717)}}
.wrap{{padding:12px 14px;display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:14px}}
.head{{padding:12px 14px 0}} .head h2{{margin:0 0 4px;font-size:16px}} .head p{{margin:0;font-size:12px;color:var(--muted-foreground,#555)}}
.wide{{grid-column:1/-1}} .wide .fig svg{{max-width:760px}}
.card{{border:1px solid var(--border,#ddd);border-radius:var(--radius,8px);padding:10px 12px;background:#fff;color:#171717}}
.card h3{{margin:0 0 2px;font-size:14px}} .card code{{font-size:11px;color:#777;font-weight:normal}}
.sub{{margin:0 0 6px;font-size:12px;color:#555}} .fig svg{{width:100%;height:auto;display:block}}
.kv{{display:flex;gap:8px;font-size:12px;line-height:1.5;margin-top:4px}} .k{{flex:0 0 3.2em;color:#888}}
</style></head><body><div class="head"><h2>{title}</h2><p>{intro}</p></div><div class="wrap">{''.join(cards)}</div></body></html>"""


def build(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    # 連立方程式：解なしの例（教科書 例題2.4 と同じ型の2元版）
    rows_u, case_u, sol_u, after_u = solve_data([["1", "1", "3"], ["1", "-1", "1"]])
    rows_n, case_n, _, after_n = solve_data([["1", "1", "1"], ["2", "2", "3"]])
    figs = [
        ("最小限", FT.solve_lines(rows_u, case_u, sol_u, "minimal"), "x + y = 3、x − y = 1（解が1つ）"),
        ("最小限", FT.solve_lines(rows_n, case_n, None, "minimal"), "x + y = 1、2x + 2y = 3（解なし）"),
        ("比べる", FT.solve_lines(rows_n, case_n, None, "contrast"), "解なしの問題を、3つの場合と並べる"),
        ("式とつなぐ", FT.solve_lines(rows_n, case_n, None, "linked", after_n), "拡大係数行列の行と直線を同じ色に"),
        ("段を追う", FT.solve_lines(rows_u, case_u, sol_u, "steps", after_u), "掃き出しの前後（解が1つ）"),
    ]
    p = out / "solve_lines.html"
    p.write_text(page("連立1次方程式（2元）を直線で", "数値は計算エンジンの結果。同じ題材を、デザインの考え方を変えて描いた。", figs), encoding="utf-8")
    written.append(p)
    # 固有ベクトル：教科書 例題4.1 の行列
    A = [["1", "1"], ["4", "1"]]
    eigs = eigen_data(A)
    figs = [(name, FT.eigen(A, eigs, v), "教科書 例題4.1 の A = (1 1 / 4 1)、λ = 3, −1")
            for name, v in [("最小限", "minimal"), ("全体を見る", "sweep"), ("段を追う", "sequence"), ("式とつなぐ", "linked")]]
    p = out / "eigen.html"
    p.write_text(page("固有ベクトル（x と Ax）", "数値は計算エンジンの結果（固有値・固有ベクトル）。", figs), encoding="utf-8")
    written.append(p)
    # 1次変換と行列式
    A = [["2", "1"], ["1", "2"]]
    figs = [(name, FT.linmap(A, v), "A = (2 1 / 1 2)、det A = 3")
            for name, v in [("最小限", "minimal"), ("全体を見る", "grid"), ("比べる", "det_cases"), ("式とつなぐ", "linked")]]
    p = out / "linmap.html"
    p.write_text(page("1次変換と行列式", "数値は計算エンジンの結果。", figs), encoding="utf-8")
    written.append(p)
    return written


if __name__ == "__main__":
    for p in build(Path(sys.argv[1] if len(sys.argv) > 1 else "figure_gallery")):
        print(p, round(p.stat().st_size / 1024), "KB")
