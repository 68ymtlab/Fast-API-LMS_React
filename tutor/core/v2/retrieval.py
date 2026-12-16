"""M4 根拠の取得：DeepRAGSearcher を検索だけに使う（回答の生成はしない）。"""
from __future__ import annotations

import os
import re
import threading

_SEARCHER = None
_LOCK = threading.Lock()


def default_searcher():
    """プロセスで1つだけ作る（埋め込みの読み込みが重いので使い回す）。"""
    """既定は 338塊（units_v2）。TUTOR_V2_RETRIEVER=entities で以前のエンティティ検索（DeepRAGSearcher）に戻せる。"""
    global _SEARCHER
    with _LOCK:
        if _SEARCHER is None:
            from . import units

            mode = os.environ.get("TUTOR_V2_RETRIEVER", "units")
            if mode == "units" and units.available():
                _SEARCHER = units.UnitSearcher()
            else:
                from deeprag_search import DeepRAGSearcher

                _SEARCHER = DeepRAGSearcher()
        return _SEARCHER


def section_name(section: str) -> str:
    """「## 行列の対角化（diagonalizations of matrices）」→「行列の対角化」"""
    s = re.sub(r"^#+\s*", "", section or "").strip()
    s = re.sub(r"[（(][^（）()]*[A-Za-z][^（）()]*[）)]\s*$", "", s).strip()
    return s


def search(searcher, query: str, *, top_k: int = 5, decompose: bool = False, extra_queries: list[str] | None = None) -> dict:
    kw = {"extra_queries": extra_queries} if extra_queries else {}
    res = searcher.search(query, top_k=top_k, generate_answer=False, allow_fail_decompose=decompose, **kw)
    results = list(res.get("results") or [])[:top_k + 2]  # 例題に添えた定義・定理の分だけ多くてよい
    return {"query": query, "results": results, "context": res.get("context") or "",
            "knowledge_mode": res.get("knowledge_mode"),
            # 検索器が返す全体の並び（塊の番号）。qa の流れが、最初の検索の上位の塊を答えの材料に必ず入れるのに使う
            "ranking": list(res.get("ranking") or []),
            # 並べ替えの前の絞り込み（units）。埋め込みが使えず全塊に戻ったら fallback に理由が入る
            "prefilter": res.get("prefilter")}


def build_context(hit: dict, max_chars: int = 9000, per_item: int = 1800) -> str:
    """番号つきの抜粋。各抜粋に教科書の場所（節番号・小見出し・例題）を付ける。回答は最後に「根拠: [n]」で番号を示す。"""
    from . import cite

    lines = []
    for i, r in enumerate(hit.get("results") or []):
        where = cite.place(cite.locate(r)) or "場所不明"
        body = (r.get("content") or "").strip()
        for f in r.get("figures") or []:  # 本文の図の参照「(images/…)」は説明文に置きかえる（モデルにパスを書かせない）
            body = re.sub(r"\(?" + re.escape(f["path"]) + r"\)?", f"（図: {f['caption']}）", body)
        body = re.sub(r"\(?images/[^)\s]+\)?", "（図）", body)
        if len(body) > per_item:
            body = body[:per_item] + "…（以下略）"
        lines.append(f"[{i + 1}] 場所: {where} ／ 種類: {r.get('type', '')}\n{body}")
        if r.get("latex"):
            lines.append(f"    数式: {r['latex']}")
    return "\n".join(lines)[:max_chars]


def top_sections(results: list[dict], n: int = 3) -> list[str]:
    out = []
    for r in results[:n]:
        s = r.get("section") or ""
        out.append(s)
    return out


def sections_for_prompt(results: list[dict], n: int = 3) -> list[str]:
    from . import cite

    seen = []
    for r in results:
        nm = cite.place(cite.locate(r))
        if nm and nm not in seen:
            seen.append(nm)
        if len(seen) >= n:
            break
    return seen


def citations(results: list[dict], text: str = "", max_items: int = 1, used: list[int] | None = None) -> list[dict]:
    """出典。回答が「根拠: [n]」で示した抜粋を優先し、無ければ最上位 1 件（教科書の場所に直して示す）。"""
    from . import cite

    return cite.from_results(results, used, max_items=max_items)


def citations_by_heading(results: list[dict], text: str = "", max_items: int = 2) -> list[dict]:
    """本文が名前で触れた節を優先して1〜2件。触れていなければ最上位の1件。"""
    cands = []
    for r in results:
        raw = r.get("section") or ""
        nm = section_name(raw)
        if nm and nm not in [c["name"] for c in cands]:
            cands.append({"name": nm, "raw": raw, "type": r.get("type", "")})
    mentioned = [c for c in cands if c["name"] and c["name"] in (text or "")]
    chosen = (mentioned or cands[:1])[:max_items]
    return [{"label": f"教科書「{c['name']}」", "section": c["raw"]} for c in chosen]
