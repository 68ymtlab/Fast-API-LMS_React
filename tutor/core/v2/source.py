"""出典の本文：教科書 Markdown から、出典の場所（行番号）を含むまとまりを切り出して返す。

教科書の本文はリポジトリに入れない。実行時に TUTOR_BOOK_MD（既定は研究側ワークスペースの教科書）を読む。
切り出す範囲:
  - 例題・定理の出典 … その例題/定理の始まりから、次の例題/定理か見出しの手前まで
  - それ以外          … その行を含む小見出し（## …）のまとまり。長いときは前後を詰める
"""
from __future__ import annotations

import importlib.util
import os
import re
import threading
from pathlib import Path

# 教科書の本文と図は tutor/data/book/（git 管理外。sync_from_agents.sh が研究側から写す）。TUTOR_BOOK_DIR で変えられる
BOOK_DIR_DEFAULT = Path(__file__).resolve().parents[2] / "data" / "book"
BOOK_FILE = "book_merged_fixed.md"
MAX_LINES = 120  # 長い小見出しは、出典の行のまわりこの行数まで

_CACHE: dict = {}
_LOCK = threading.Lock()


def _scan_mod():
    p = Path(__file__).resolve().parents[2] / "scripts" / "build_citation_index.py"
    spec = importlib.util.spec_from_file_location("build_citation_index", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def book_dir() -> Path:
    return Path(os.environ.get("TUTOR_BOOK_DIR") or BOOK_DIR_DEFAULT)


def book_path() -> Path:
    return Path(os.environ.get("TUTOR_BOOK_MD") or (book_dir() / BOOK_FILE))


def _load() -> dict:
    with _LOCK:
        p = book_path()
        key = (str(p), p.stat().st_mtime if p.exists() else None)
        if _CACHE.get("key") != key:
            if not p.exists():
                raise FileNotFoundError(f"教科書が見つかりません: {p}")
            lines = p.read_text(encoding="utf-8").split("\n")
            mod = _scan_mod()
            scan = mod.scan_book(lines)
            _CACHE.update(key=key, lines=lines, scan=scan, mod=mod)
        return _CACHE


def _is_heading(mod, line: str) -> bool:
    return bool(mod.HEADING_RE.match(line)) and not mod.VIDEO_MARK_RE.match(line)


def passage(line: int, label: str | None = None) -> dict:
    """line は 1 始まり。{title, md, start, end, focus}（focus は md の中での出典の行、0 始まり）。"""
    c = _load()
    lines, scan, mod = c["lines"], c["scan"], c["mod"]
    n = len(lines)
    line = max(1, min(int(line), n))
    unit = scan["per_line"][line - 1]

    # まとまり（同じ節・小見出しが続く範囲）
    s = line
    while s > 1 and scan["per_line"][s - 2] == unit:
        s -= 1
    e = line
    while e < n and scan["per_line"][e] == unit:
        e += 1

    if label:
        lb = next((x for x in scan["labels"] if x["label"] == label and s <= x["line"] <= e), None) or \
            next((x for x in scan["labels"] if x["label"] == label), None)
        if lb:
            s = lb["line"]
            starts = [x["line"] for x in scan["labels"] if x["line"] > s]
            e2 = min(starts) - 1 if starts else n
            k = s
            while k < min(e2, n):  # 次の見出しの手前まで
                if _is_heading(mod, lines[k]):
                    break
                k += 1
            e = min(e2, k, s + MAX_LINES)
            line = s
    if e - s + 1 > MAX_LINES:
        s = max(s, line - MAX_LINES // 3)
        e = min(e, s + MAX_LINES - 1)

    body = []
    focus = 0
    for i in range(s, e + 1):
        t = lines[i - 1]
        if mod.VIDEO_MARK_RE.match(t):
            continue  # 動画の目印は出さない
        if i == line:
            focus = len(body)
        body.append(re.sub(r"^#{1,3}[ 　]*", "#### ", t) if _is_heading(mod, t) else t)
    # 出典の行を、それを含む段落（空行で区切られたまとまり）の頭に寄せる。数式の途中に目印を入れないため
    while focus > 0 and body[focus - 1].strip():
        focus -= 1
    sec_no, sec_title, sub = unit
    title = " ".join(x for x in [sec_no or "", sub or sec_title, label or ""] if x).strip()
    return {"title": title, "md": "\n".join(body).strip("\n"), "start": s, "end": e, "focus": focus}
