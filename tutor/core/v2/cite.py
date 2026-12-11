"""出典：検索結果のエンティティを教科書の場所（節番号・小見出し・例題/定理）に直して示す。

場所は tutor/data/stage4/citation_index.json（tutor/scripts/build_citation_index.py が作る）から引く。
索引が無いときは、エンティティの「## 見出し」だけで示す（以前と同じ）。
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

_INDEX: dict | None = None
_LOCK = threading.Lock()


def _index_path() -> Path:
    stage4 = os.environ.get("TUTOR_STAGE4_DIR") or str(Path(__file__).resolve().parents[2] / "data" / "stage4")
    return Path(stage4) / "citation_index.json"


def index() -> dict:
    global _INDEX
    with _LOCK:
        if _INDEX is None:
            p = _index_path()
            try:
                _INDEX = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _INDEX = {"entities": {}, "labels": []}
        return _INDEX


def set_index(data: dict | None) -> None:
    """テスト用：索引を差しかえる（None で読み直し）。"""
    global _INDEX
    with _LOCK:
        _INDEX = data


def _heading_name(section: str) -> str:
    s = re.sub(r"^#+\s*", "", section or "").strip()
    return re.sub(r"[（(][^（）()]*[A-Za-z][^（）()]*[）)]\s*$", "", s).strip()


def locate(result: dict) -> dict:
    """検索結果1件 → {sec_no, sec_title, sub, label}。"""
    if result.get("source") == "units_v2":
        return {"sec_no": result.get("sec_no"), "sec_title": result.get("sec_title") or "",
                "sub": result.get("sub") or "", "label": result.get("label"), "line": None, "uid": result.get("uid")}
    eid = result.get("entity_id") or result.get("id") or ""
    loc = (index().get("entities") or {}).get(eid)
    if loc:
        return {"sec_no": loc.get("sec_no"), "sec_title": loc.get("sec_title") or "",
                "sub": loc.get("sub") or "", "label": loc.get("label"), "line": loc.get("line")}
    return {"sec_no": None, "sec_title": "", "sub": _heading_name(result.get("section", "")), "label": None,
            "line": None}


def place(loc: dict, *, with_label: bool = True) -> str:
    """「4.2「固有値・固有ベクトル」例題4.1」「3.1「一般の行列式」」「「ベクトル空間」」。"""
    name = loc.get("sub") or loc.get("sec_title") or ""
    head = f"{loc['sec_no']}「{name}」" if loc.get("sec_no") and name else (
        loc.get("sec_no") or (f"「{name}」" if name else ""))
    if with_label and loc.get("label"):
        return f"{head} {loc['label']}".strip()
    return head


def _cite(loc: dict) -> dict:
    where = place(loc)
    return {"label": ("教科書" if where.startswith("「") else "教科書 ") + where, "section": loc.get("sec_no") or "", "sub": loc.get("sub") or "",
            "example": loc.get("label"), "line": loc.get("line"), "uid": loc.get("uid")}


def _key(loc: dict) -> tuple:
    return (loc.get("sec_no"), loc.get("sub") or loc.get("sec_title"), loc.get("label"))


# ---------------------------------------------------------------------------
# 回答の本文から「根拠: [1][3]」を取り出す
# ---------------------------------------------------------------------------

_REFS_LINE = re.compile(r"(?m)^[ \t]*[（(]?\s*根拠\s*[:：]\s*((?:\[\s*\d+\s*\][\s,、]*)+)[)）]?[ \t]*$\n?")


def split_refs(text: str, keep_tags: bool = False) -> tuple[str, list[int]]:
    """本文から根拠の行を取り除き、番号（1始まり）を返す。行が無ければ []。
    keep_tags：聞かれたことだけに答える回答（strict_answer）のつなぎの文の根拠（「〔根拠: [1]〕」「根拠: [1, 2]」の行）を残す。
    つなぎの段落（[[bridge]]）の後の根拠の行も、その段落の根拠として読むので消さない（PoC g1h の i275 で、根拠の行が消えて
    つなぎの文 6 つが「根拠なし」として消えた）。"""
    nums: list[int] = []
    for m in _REFS_LINE.finditer(text or ""):
        nums += [int(n) for n in re.findall(r"\d+", m.group(1))]
    cleaned = (text or "").rstrip() if (keep_tags and "[[bridge]]" in (text or "")) else _REFS_LINE.sub("", text or "").rstrip()
    # 本文中に残った [1] などの番号も消す（学生には意味がない）。数式の中（\sqrt[3]{8} など）は触らない
    parts = re.split(r"(\$\$.*?\$\$|\$[^$\n]*?\$|\\\[.*?\\\]|\\\(.*?\\\))", cleaned, flags=re.S)

    def strip_nums(p: str) -> str:
        if not keep_tags:
            return re.sub(r"\s?\[(\d{1,2})\](?!\()", "", p)
        # 「根拠」の直後の [n] は残す
        return re.sub(r"\s?\[(\d{1,2})\](?!\()", lambda m: m.group(0) if "根拠" in p[max(0, m.start() - 12):m.start()] else "", p)

    cleaned = "".join(p if i % 2 else strip_nums(p) for i, p in enumerate(parts))
    seen: list[int] = []
    for n in nums:
        if n not in seen:
            seen.append(n)
    return cleaned, seen


def from_results(results: list[dict], used: list[int] | None = None, max_items: int = 1) -> list[dict]:
    """使った抜粋（番号）があればそれ、無ければ最上位 1 件。同じ場所は 1 回だけ。"""
    picked: list[dict] = []
    order = [n - 1 for n in (used or []) if 1 <= n <= len(results)] or ([0] if results else [])
    for i in order:
        loc = locate(results[i])
        if not place(loc):
            continue
        if _key(loc) in [_key(p) for p in picked]:
            continue
        picked.append(loc)
        if len(picked) >= max_items:
            break
    return [_cite(p) for p in picked]


# ---------------------------------------------------------------------------
# 計算の答えの出典：操作と特別な場合ごとに、同じ手順の例題・定理
# ---------------------------------------------------------------------------

def _by_label(name: str) -> dict | None:
    for lb in index().get("labels") or []:
        if lb.get("label") == name:
            return {"sec_no": lb.get("sec_no"), "sec_title": lb.get("sec_title") or "", "sub": lb.get("sub") or "",
                    "label": name, "line": lb.get("line")}
    return None


def _first(pred) -> dict | None:
    """条件に合うエンティティのうち、教科書でいちばん前にあるもの。"""
    hits = [v for v in (index().get("entities") or {}).values() if pred(v) and v.get("line")]
    return min(hits, key=lambda v: v["line"]) if hits else None


def _by_sub(sub: str, sec_no: str | None = None) -> dict | None:
    v = _first(lambda x: x.get("sub") == sub and (sec_no is None or x.get("sec_no") == sec_no))
    return ({"sec_no": v.get("sec_no"), "sec_title": v.get("sec_title") or "", "sub": sub, "label": None,
             "line": v["line"]} if v else None)


def _by_sec(sec_no: str) -> dict | None:
    v = _first(lambda x: x.get("sec_no") == sec_no)
    return ({"sec_no": sec_no, "sec_title": v.get("sec_title") or "", "sub": "", "label": None, "line": v["line"]}
            if v else None)


def calc_target(op: str, special: str = "none", n: int | None = None) -> tuple[str, str]:
    """(種類, 値)。種類は label / sub / sec。"""
    special = special or "none"
    if op == "det":
        return ("sub", "２次行列式") if n == 2 else ("label", "例題3.2")
    if op == "inverse":
        if n == 2:
            return ("label", "定理2.2")
        return ("label", "定理3.10") if special == "no_inverse" else ("label", "定理2.4")
    if op == "solve":
        return {"no_solution": ("label", "例題2.4"), "infinite_solutions": ("label", "例題2.5")}.get(
            special, ("label", "例題2.2"))
    if op in ("rank", "rref"):
        return ("sub", "掃き出し法")
    if op == "eigen":
        return ("label", "例題4.2") if special == "complex_eigen" else ("label", "例題4.1")
    if op == "diagonalize":
        return ("label", "定理4.3") if special == "not_diagonalizable" else ("label", "例題4.3")
    if op == "power":
        return ("sub", "対角化の応用")
    if op == "independence":
        return ("label", "定理4.2")
    if op == "inner":
        return ("label", "例題1.3") if n == 2 else ("label", "例題1.4")
    if op == "cross":
        return ("sub", "空間ベクトルの外積")
    if op == "norm":
        return ("sub", "平面ベクトル") if n == 2 else ("sub", "空間ベクトル")
    if op == "product":
        return ("sub", "行列の積")
    if op == "transpose":
        return ("sub", "転置行列")
    return ("", "")


def _units_target(kind: str, val: str) -> dict | None:
    """計算の出典を 338塊から探す（例題・定理の番号 / 小見出し / 節番号）。"""
    from . import units

    if not units.available():
        return None
    d = units.data()
    for uid in d["order"]:
        loc = d["loc"][uid]
        if ((kind == "label" and loc["label"] == val and loc["kind"] in ("例題", "定理", "定義"))
                or (kind == "sub" and loc["sub"] == val) or (kind == "sec" and loc["sec_no"] == val)):
            return {**loc, "line": None, "uid": uid}
    return None


def for_calc(op: str, special: str = "none", n: int | None = None) -> list[dict]:
    kind, val = calc_target(op, special, n)
    loc = _units_target(kind, val) if kind else None
    if loc:
        return [_cite(loc)]
    loc = {"label": _by_label, "sub": _by_sub, "sec": _by_sec}.get(kind, lambda _v: None)(val) if kind else None
    return [_cite(loc)] if loc and place(loc) else []
