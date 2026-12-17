"""教科書の図：検索した塊に付いている図を、回答の本文の中（[[fig:F28]] の位置）に出す。

図の一覧は tutor/data/units/figures.json（研究側 rag/decisionrag/bench_v2/figures_v1.json の写し）。
図ごとに説明文（caption）と、回答の本文に入れてよいか（inline_ok）を持つ。手書き文字の見本や、
黒地で中身が読み取りにくい図などは inline_ok=false にしてあり、出典の表示でだけ出す。

決め方:
  - 抜粋（検索した塊）に付いている図だけを候補としてモデルに見せる。図の中身はモデルには見えないので、説明文で選ばせる。
  - モデルは役に立つときだけ、本文の適切な位置に [[fig:F28]] を単独の行で書く（最大 MAX_INLINE 枚）。
  - 候補にない番号、重複、上限を超えた分はコードで消す。学生が「入れない」設定にしたとき、隠した図は候補にしない。
"""
from __future__ import annotations

import re

MAX_INLINE = 2
TOKEN_RE = re.compile(r"\[\[\s*fig\s*:\s*(F\d{2,3}|T\d)\s*\]\]")  # F..: 教科書の図、T.: テンプレートの図


def candidates(results: list[dict], hidden: set[str] | frozenset = frozenset()) -> list[dict]:
    """検索結果に付いている図のうち、回答に入れてよいもの（順位順・重複なし）。"""
    out, seen = [], set()
    for i, r in enumerate(results):
        for f in r.get("figures") or []:
            if not f.get("inline_ok") or f["id"] in hidden or f["id"] in seen:
                continue
            seen.add(f["id"])
            out.append({**f, "ref": i + 1})
    return out


def context_lines(cands: list[dict]) -> str:
    """モデルに渡す図の一覧（抜粋の番号つき）。"""
    cands = [f for f in cands if not f.get("template") and "ref" in f]  # システムが描く図は figplan が別に渡す
    if not cands:
        return ""
    lines = ["使ってよい教科書の図（中身は説明文のとおり。役に立つときだけ使う）:"]
    for f in cands:
        lines.append(f"- [[fig:{f['id']}]]（抜粋 [{f['ref']}] の図）: {f['caption']}")
    return "\n".join(lines)


def place(text: str, cands: list[dict], *, max_inline: int = MAX_INLINE) -> tuple[str, list[dict], dict]:
    """本文の [[fig:..]] を確かめて、使う図の一覧を返す。図の行は前後を空行にして単独の段落にする。"""
    allowed = {f["id"]: f for f in cands}
    used: list[dict] = []
    dropped: list[str] = []

    def repl(m: re.Match) -> str:
        fid = m.group(1)
        n_book = sum(1 for u in used if not u["id"].startswith("T"))
        within = fid.startswith("T") or n_book < max_inline  # 上限は教科書の図だけに数える（テンプレートの図は別枠で1枚）
        if fid in allowed and fid not in [u["id"] for u in used] and within:
            used.append(allowed[fid])
            return f"\n\n[[fig:{fid}]]\n\n"
        dropped.append(fid)
        return ""

    out = TOKEN_RE.sub(repl, text or "")
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    # 位置の直しは教科書の図だけ（テンプレートの図は前後の文を figplan で確かめる）
    out, moved = relocate(out, {u["id"]: u["caption"] for u in used if not u["id"].startswith("T")})
    info = {"candidates": [f["id"] for f in cands], "used": [u["id"] for u in used], "dropped": dropped,
            "moved": moved}
    return out, used, info


_CITE_PARA = re.compile(r"書いてあ|書かれて|に載って|節に|節で|節の|教科書の")
_STOP = set("のをにはがとでもてしたるるですますこと図")


def _grams(s: str) -> set[str]:
    s = re.sub(r"\$[^$]*\$", " ", s or "")  # 数式は比べない
    s = re.sub(r"[\s（）()、。,.:：・\-−+=×]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1) if not (s[i] in _STOP and s[i + 1] in _STOP)}


def relocate(text: str, captions: dict[str, str]) -> tuple[str, list[str]]:
    """図の行を、説明文といちばん重なる段落の直後に移す（モデルが最後にまとめて置いたときの直し）。
    いまの位置の直前の段落と同じくらい重なるなら動かさない。出典を述べる段落（〜に書いてあります）の後ろには置かない。"""
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    moved: list[str] = []
    for fid, cap in captions.items():
        tok = f"[[fig:{fid}]]"
        idx = next((i for i, p in enumerate(paras) if p.strip() == tok), None)
        if idx is None:
            continue
        g = _grams(cap)
        body = [(i, p) for i, p in enumerate(paras) if not TOKEN_RE.fullmatch(p.strip())]

        def score(p: str) -> float:
            return len(g & _grams(p)) / (len(g) or 1)

        prev = next((p for i, p in reversed(body) if i < idx), "")
        cands = [(score(p), i) for i, p in body if not _CITE_PARA.search(p)]
        if not cands:
            continue
        best_s, best_i = max(cands, key=lambda x: (x[0], -x[1]))
        prev_ok = prev and not _CITE_PARA.search(prev)
        if prev_ok and score(prev) >= best_s:
            continue
        target = paras[best_i]
        paras.pop(idx)
        paras.insert(next(j for j, p in enumerate(paras) if p is target) + 1, tok)
        moved.append(fid)
    return "\n\n".join(paras), moved


def strip_tokens(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", TOKEN_RE.sub("", text or "")).strip()


def public(figs: list[dict], results: list[dict] | None = None) -> list[dict]:
    """画面に渡す形。src は教科書フォルダの中の相対パス（images/…）。"""
    from . import cite

    out = []
    for f in figs:
        where = ""
        if results and f.get("ref") and f["ref"] <= len(results):
            where = cite.place(cite.locate(results[f["ref"] - 1]), with_label=True)
        out.append({"id": f["id"], "src": f["path"], "caption": f["caption"], "uid": f.get("uid"),
                    "where": where})
    return out
