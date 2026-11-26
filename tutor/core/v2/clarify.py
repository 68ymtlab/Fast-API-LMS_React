"""M2 曖昧さの判定と M3 聞き返し（設計書 3.3・6章）。聞くかどうかはコードが決める。"""
from __future__ import annotations

import re

from . import prompts_v2 as P
from . import cite
from .retrieval import section_name  # noqa: F401
from .router import NO_CLARIFY_RE, default_interpretations
from .verify import char_count, remove_forbidden

OMAKASE = {"id": "omakase", "label": "おまかせ"}


_CTRL_LATEX = [("\x08", "\\b"), ("\x0c", "\\f"), ("\t", "\\t"), ("\r", "\\r")]


def unjson_latex(s: str) -> str:
    """JSON の中の LaTeX が「\\b」「\\t」などのエスケープとして読まれた分を戻す（\\boldsymbol → 後退文字 + oldsymbol）。"""
    for ch, rep in _CTRL_LATEX:
        s = re.sub(re.escape(ch) + r"(?=[A-Za-z])", lambda m: rep, s)
    return re.sub(r"\n(?=(?:eq|abla|ot|u|ewline)\b)", lambda m: "\\n", s)


def topic_key(type_json: dict, text: str) -> str:
    t = (type_json.get("topic") or "").strip()
    if t:
        return t
    q = re.sub(r"[？?！!。．\s]+", "", text or "")
    q = re.sub(r"(って何|とは何|とは|ってなに|教えて|について|の意味は)", "", q)
    return q[:24]


def gate(state: dict, type_json: dict, text: str) -> tuple[bool, str]:
    """聞き返しを考えるか（3.3 の『聞き返さない条件』）。"""
    if type_json.get("has_concrete_object"):
        return False, "concrete_object"
    if not (type_json.get("term_only") or not type_json.get("goal_clear", True)):
        return False, "goal_clear"
    if NO_CLARIFY_RE.search(text or ""):
        return False, "student_asked_no_clarify"
    if state.get("last_kind") == "clarify":
        return False, "previous_turn_was_clarify"
    if topic_key(type_json, text) in (state.get("clarify_used") or []):
        return False, "already_clarified_topic"
    return True, "candidate"


def decide(ctx, text: str, type_json: dict) -> dict:
    """解釈ごとに上位3件を検索し、上位の節が割れるかを見る。"""
    interps = list(type_json.get("interpretations") or [])
    if len(interps) < 2:
        interps = default_interpretations(topic_key(type_json, text))
    per = []
    interps = interps[:3]
    # 切り口ごとの検索は互いに独立なので並列にする（順に回すと 3 倍かかる）
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=max(1, len(interps))) as ex:
        hits = list(ex.map(lambda it: ctx.retrieve(it["query"], top_k=3, decompose=False), interps))
    for i, (it, hit) in enumerate(zip(interps, hits)):
        res = hit["results"]
        per.append({
            "id": f"opt{i + 1}", "label": it["label"], "query": it["query"], "goal": it.get("goal", "image"),
            "top_sections": [cite.place(cite.locate(r), with_label=False) for r in res],
            "section_name": cite.place(cite.locate(res[0]), with_label=False) if res else "",
            "found": bool(res),
            "top_hit": (res[0].get("content", "") + (" " + res[0].get("latex", "") if res[0].get("latex") else "")) if res else "",
        })
    usable = [p for p in per if p["found"]]
    tops = {p["top_sections"][0] for p in usable}
    split = len(usable) >= 2 and len(tops) >= 2
    return {"kind": "purpose", "split": split, "interpretations": per,
            "dropped": [p["label"] for p in per if not p["found"]],
            "reason": ("top sections differ" if split else
                       ("fewer than 2 interpretations with hits" if len(usable) < 2 else "top sections agree"))}


def build(ctx, text: str, type_json: dict, amb: dict) -> tuple[str, list[dict]]:
    """暫定の答え 1〜2 文＋問い 1 文、選択肢（教科書の言葉）＋おまかせ。"""
    options = [p for p in amb["interpretations"] if p["found"]][:3]
    top_hit = options[0]["top_hit"] if options else ""
    data = ctx.llm.json("clarify", P.CLARIFY_SYSTEM, P.clarify_user(text, top_hit, options),
                        schema_name="v2_clarify", schema=P.CLARIFY_SCHEMA, max_tokens=400, temperature=0.2)
    provisional = unjson_latex((data.get("provisional") or "").strip()) if isinstance(data, dict) else ""
    provisional, _ = remove_forbidden(provisional)
    if not provisional or char_count(provisional) > 160:
        provisional = (provisional[:120] + "…") if provisional else ""
    labels = data.get("labels") if isinstance(data, dict) else None
    out_opts = []
    for i, o in enumerate(options):
        label = o["label"]
        if isinstance(labels, list) and i < len(labels) and isinstance(labels[i], str) and 4 <= len(labels[i].strip()) <= 40:
            label = unjson_latex(labels[i].strip())
        out_opts.append({"id": o["id"], "label": label, "query": o["query"], "goal": o["goal"],
                         "section_name": o["section_name"]})
    text_md = (provisional + "\n\n" if provisional else "") + P.CLARIFY_QUESTION
    return text_md, out_opts


def pick(pending: dict, choice_id: str) -> dict | None:
    opts = pending.get("options") or []
    if not opts:
        return None
    if choice_id == "omakase":
        return opts[0]
    for o in opts:
        if o["id"] == choice_id:
            return o
    return None
