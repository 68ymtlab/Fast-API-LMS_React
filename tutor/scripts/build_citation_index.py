#!/usr/bin/env python3
"""教科書の中の位置（節番号・小見出し・例題/定理の番号）を、知識ベースのエンティティごとに引けるようにする。

なぜ必要か:
  embeddings.json のエンティティは「## 見出し」の文字列しか持っておらず、節番号（4.2 など）や
  例題番号を持たない。さらに教科書 Markdown の「#　4.2　固有値・固有ベクトル」は # の後が全角空白で
  見出しとして認識されず、4.2 の内容がすべて直前の「1次独立性・1次従属性」に入っていた。
  ここでは各エンティティの数式を教科書本文から探して位置を取り戻し、そこから節番号・小見出し・
  例題/定理の番号を決める。数式のないエンティティは、ID の並び（＝教科書の順）で前後から補う。

出力（tutor/data/stage4/citation_index.json）には見出しと番号だけを入れ、本文は入れない。

  uv run --python 3.12 python tutor/scripts/build_citation_index.py \
      [--book <教科書 Markdown>] [--embeddings tutor/data/stage4/embeddings.json] [--out ...]
"""
from __future__ import annotations

import argparse
import bisect
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_BOOK = REPO / "tutor" / "data" / "book" / "book_merged_fixed.md"  # sync_from_agents.sh が写す（git 管理外）
DEFAULT_EMB = REPO / "tutor" / "data" / "stage4" / "embeddings.json"
DEFAULT_OUT = REPO / "tutor" / "data" / "stage4" / "citation_index.json"

# 見出し（# の後が半角でも全角空白でもよい）
HEADING_RE = re.compile(r"^(#{1,3})[ \u3000\t]*(.+?)\s*$")
# 節番号「4.2」「3.1」「1.3」（全角数字・全角ピリオドも）
SECNO_RE = re.compile(r"^(?:#\s*)?[（(]?([0-9０-９]+)[.．]([0-9０-９]+)")
APPENDIX_RE = re.compile(r"^(付録[A-ZＡ-Ｚ])")
# 例題・定理などの「始まり」の行（文中の参照「定理3.1と…」は拾わない）
LABEL_RE = re.compile(
    r"^\s*(?:\*\*)?(例題|定理|定義|系|問)[ \u3000]*([0-9０-９]+)[.．]([0-9０-９]+)(?:\*\*)?"
    r"(?=\s|\u3000|&emsp;|$|\*\*)"
)
# 動画の目印 ### ＜（…）＞ は見出しとして扱わない
VIDEO_MARK_RE = re.compile(r"^#{1,3}\s*＜")
# 番号のない大見出しのうち、直前の節番号を引き継がないもの
NO_INHERIT = ("ベクトル空間と線形写像", "コラム", "期末試験")
LABEL_SPAN = 40  # 例題/定理の始まりから、この行数までをその例題/定理の範囲とみなす

Z2H = str.maketrans("０１２３４５６７８９．ＡＢＣＤＥＦ", "0123456789.ABCDEF")


def clean_title(t: str) -> str:
    t = re.sub(r"^#+\s*", "", t).strip()
    t = re.sub(r"[（(][^（）()]*[A-Za-z][^（）()]*[）)]\s*$", "", t).strip()  # 英語の副題
    return t


def strip_secno(t: str) -> str:
    return re.sub(r"^[0-9０-９]+[.．][0-9０-９]+[\s\u3000]*", "", t).strip()


def load_entities(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    ents = d.get("entities") if isinstance(d, dict) else d
    if isinstance(ents, dict):
        ents = [dict(v, id=k) for k, v in ents.items()]
    return ents


def ent_num(eid: str) -> int:
    m = re.search(r"(\d+)$", eid or "")
    return int(m.group(1)) if m else 10**9


def repair_latex(s: str) -> str:
    """JSON で \\b \\r \\t \\f が制御文字になってしまったものを元に戻す。"""
    return (s or "").replace("\x08", "\\b").replace("\r", "\\r").replace("\t", "\\t").replace("\x0c", "\\f")


def norm(s: str) -> str:
    s = repair_latex(s)
    s = re.sub(r"\\begin\{eqnarray\*?\}|\\end\{eqnarray\*?\}|\\hspace\{[^}]*\}|\\quad|\\;|\\,|\\!|&emsp;|&|\\\\", "", s)
    s = s.replace("\\_", "_")
    return re.sub(r"[\s$]", "", s)


def scan_book(lines: list[str]) -> dict:
    """行ごとに（節番号, 節タイトル, 小見出し）と、例題/定理の始まりを求める。"""
    sec_no, sec_title, sub = None, "", ""
    per_line = []
    labels = []
    for i, line in enumerate(lines):
        if not VIDEO_MARK_RE.match(line):
            m = HEADING_RE.match(line)
            if m:
                level, title = len(m.group(1)), m.group(2).strip()
                t = clean_title(title)
                if level <= 2 and not t.startswith("第") and not t.startswith("期末試験"):
                    sm = SECNO_RE.match(t.translate(Z2H))
                    am = APPENDIX_RE.match(t)
                    if sm:
                        sec_no = f"{int(sm.group(1))}.{int(sm.group(2))}"
                        sec_title = strip_secno(t).replace("（発展）", "").strip()
                        sub = ""
                    elif am:
                        sec_no, sec_title, sub = am.group(1).translate(Z2H), t, ""
                    elif level == 1:
                        if t.startswith(NO_INHERIT):
                            sec_no, sec_title = None, t
                        sub = ""
                    else:  # level 2 の番号なし小見出し
                        if t.startswith(NO_INHERIT):
                            sec_no, sec_title = None, ""
                        sub = t
                    if level == 2 and (sm or am):
                        sub = ""
        lm = LABEL_RE.match(line)
        if lm:
            labels.append({"label": f"{lm.group(1)}{int(lm.group(2).translate(Z2H))}.{int(lm.group(3).translate(Z2H))}",
                           "line": i + 1, "sec_no": sec_no, "sec_title": sec_title, "sub": sub})
        per_line.append((sec_no, sec_title, sub))
    return {"per_line": per_line, "labels": labels}


def label_at(labels: list[dict], line_no: int, sub: str) -> str | None:
    """その行を含む例題/定理（同じ小見出しの中で、始まりから LABEL_SPAN 行以内、次の例題/定理の前）。"""
    starts = [lb["line"] for lb in labels]
    k = bisect.bisect_right(starts, line_no) - 1
    if k < 0:
        return None
    lb = labels[k]
    if lb["sub"] != sub or line_no - lb["line"] > LABEL_SPAN:
        return None
    return lb["label"]


def build(book: Path, emb: Path) -> dict:
    lines = book.read_text(encoding="utf-8").split("\n")
    scan = scan_book(lines)
    # 正規化した本文と、文字位置 → 行番号
    buf, pos = [], []
    for i, l in enumerate(lines):
        n = norm(l)
        buf.append(n)
        pos.extend([i] * len(n))
    text = "".join(buf)

    ents = sorted(load_entities(emb), key=lambda e: ent_num(e.get("id") or e.get("entity_id")))
    located: dict[str, int] = {}
    for e in ents:
        eid = e.get("id") or e.get("entity_id")
        key = norm(e.get("latex") or "")
        if len(key) < 4:
            continue
        k = text.find(key)
        if k < 0 and len(key) >= 16:
            k = text.find(key[:40])
        if k >= 0:
            located[eid] = pos[k] + 1  # 1始まりの行番号

    # 数式で見つからなかったものは、ID 順で前後の見つかったものから補う（同じ旧 section のときだけ）
    out: dict[str, dict] = {}
    order = [e.get("id") or e.get("entity_id") for e in ents]
    old_sec = {e.get("id") or e.get("entity_id"): e.get("section") or "" for e in ents}
    stats = {"entities": len(ents), "by_latex": len(located), "by_neighbor": 0, "section_only": 0}
    for idx, eid in enumerate(order):
        how = "latex"
        line_no = located.get(eid)
        if line_no is None:
            prev_l = next((located[order[j]] for j in range(idx - 1, -1, -1)
                           if order[j] in located and old_sec[order[j]] == old_sec[eid]), None)
            next_l = next((located[order[j]] for j in range(idx + 1, len(order))
                           if order[j] in located and old_sec[order[j]] == old_sec[eid]), None)
            if prev_l and next_l and next_l >= prev_l:
                line_no, how = prev_l, "neighbor"
                # 前後で節が変わるなら、前後どちらとも言えないので節だけにする
                if scan["per_line"][prev_l - 1][:3] != scan["per_line"][next_l - 1][:3]:
                    line_no = None
            elif prev_l or next_l:
                line_no, how = (prev_l or next_l), "neighbor"
        if line_no is None:
            stats["section_only"] += 1
            out[eid] = {"how": "section_only", "line": None, "sec_no": None, "sec_title": "",
                        "sub": clean_title(old_sec[eid]), "label": None}
            continue
        if how == "neighbor":
            stats["by_neighbor"] += 1
        sec_no, sec_title, sub = scan["per_line"][line_no - 1]
        out[eid] = {"how": how, "line": line_no, "sec_no": sec_no, "sec_title": sec_title,
                    "sub": sub, "label": label_at(scan["labels"], line_no, sub) if how == "latex" else None}
    moved = sum(1 for eid, v in out.items() if v["sub"] and clean_title(old_sec[eid]) != v["sub"])
    stats["section_changed"] = moved
    return {"book": book.name, "stats": stats, "labels": scan["labels"], "entities": out}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--book", type=Path, default=DEFAULT_BOOK)
    ap.add_argument("--embeddings", type=Path, default=DEFAULT_EMB)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    a = ap.parse_args()
    if not a.book.exists():
        print(f"教科書が見つかりません: {a.book}", file=sys.stderr)
        return 2
    idx = build(a.book, a.embeddings)
    a.out.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(idx["stats"], ensure_ascii=False))
    print(f"labels: {len(idx['labels'])} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
