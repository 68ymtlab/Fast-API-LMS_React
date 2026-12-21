"""計算の経路（設計書 5章・テンプレート B）：抽出 → 検証 → 確認 or 入力依頼 → sympy → 説明 → 検証 → 確認問題。"""
from __future__ import annotations

import re

from calc.extract_check import validate_extraction, vote
from calc.extract_llm import extract_problem
from calc.parse_text import detect_operation, detect_operations, is_number, normalize_entry, scan, try_parse
from calc.schema import CalcResult, ExtractedProblem
from llm_errors import LLMDownAbort

from . import check_question as CQ
from . import exercise_hint as EH
from . import generate as G
from .retrieval import citations as make_citations

CONFIRM_OPTIONS = [{"id": "confirm_ok", "label": "合っている"}, {"id": "confirm_fix", "label": "違う（直す）"}]
OPERATION_OPTIONS = [
    {"id": "op:det", "label": "行列式"},
    {"id": "op:inverse", "label": "逆行列"},
    {"id": "op:eigen", "label": "固有値・固有ベクトル"},
    {"id": "op:rank", "label": "rank（階数）"},
]
# 「行列だけ送られた」ときに try_parse に足す言葉（操作が決まっている入力の待ち）
OP_WORD = {
    "det": "行列式", "inverse": "逆行列", "rank": "rank", "rref": "簡約化", "eigen": "固有値", "diagonalize": "対角化",
    "transpose": "転置", "solve": "拡大係数行列の連立方程式", "inner": "内積", "cross": "外積", "norm": "大きさ",
    "independence": "1次独立", "product": "積", "power": "累乗",
}
CHIPS_ANSWER = [{"id": "more_detail", "label": "もっと詳しく"}, {"id": "shorter", "label": "もっと短く"}]


def op_ja(op: str) -> str:
    return G.OP_JA.get(op, op)


def echo(problem: ExtractedProblem) -> dict:
    return {"latex": G.echo_latex(problem), "operation_ja": op_ja(problem.operation)}


def request_input(ctx, op: str | None, *, reason: str = "missing_matrix", text_md: str | None = None) -> dict:
    what = op_ja(op) if op and op != "unsupported" else "計算"
    ctx.state["pending"] = {"type": "request_input", "operation": op}
    ctx.debug["route"] = "calc"
    ctx.debug["ambiguity"] = {"kind": "data_missing", "reason": reason, "operation": op}
    if op in ("inner", "cross", "norm"):
        need = "ベクトルの成分を教えてください。「a = (1, 2, 3), b = (4, 5, 6)」のように書いてもらえれば大丈夫です。"
    elif op == "solve":
        need = "連立方程式を教えてください。「x + y = 1, 2x − y = 3」のように書くか、下の欄に拡大係数行列を入れてください。"
    else:
        need = "行列を教えてください。下の欄に入れるか、「1 2 / 3 4」のように書いてもらえれば大丈夫です。"
    body = text_md or f"{what}を計算するので、{need}"
    return ctx.response("request_input", body)


def choose_operation(ctx, matrix: list[list[str]], name: str = "A") -> dict:
    ctx.state["pending"] = {"type": "choose_operation", "matrix": matrix, "name": name}
    ctx.debug["route"] = "calc"
    ctx.debug["ambiguity"] = {"kind": "operation_missing"}
    p = ExtractedProblem(operation="unsupported", matrices={name: matrix})
    return ctx.response("request_input", "この行列で何を求めますか？ 下から選ぶか、「行列式」のように書いてください。",
                        options=list(OPERATION_OPTIONS), echo={"latex": G.echo_latex(p), "operation_ja": ""})


def _ex_dump(er) -> dict:
    d = er.model_dump()
    d["candidates"] = [c for c in d.get("candidates", [])]
    d["raw_outputs"] = [r[:400] for r in d.get("raw_outputs", [])]
    return d


def from_text(ctx, text: str, ops_hint: list[str] | None = None) -> dict:
    llm = ctx.llm
    with ctx.timer("extract"):
        er = extract_problem(text, client=llm.client, model=llm.model, votes=1)
    ex = {"first": _ex_dump(er), "votes3": None}
    ctx.debug["extraction"] = ex
    hint_op = (ops_hint or [None])[0]
    if not er.candidates:
        return request_input(ctx, hint_op, reason="extraction_failed",
                             text_md="行列をうまく読み取れませんでした。下の欄に入れるか、「1 2 / 3 4」のように書いてもらえますか。")
    p = er.candidates[0]
    if p.operation == "unsupported" and hint_op:
        p = p.model_copy(update={"operation": hint_op})
    p = _with_method(p, text)
    chk = validate_extraction(p, text)
    needs, hint = chk.needs_confirmation, chk.confirmation_hint
    codes = [i.code for i in chk.issues]
    if er.used_llm and "digits_mismatch" in codes:
        with ctx.timer("extract"):
            er3 = extract_problem(text, client=llm.client, model=llm.model, votes=3, use_parser=False)
        best, vchk = vote(er3.candidates)
        ex["votes3"] = {**_ex_dump(er3), "vote_check": vchk.model_dump()}
        if best is not None:
            p = best
            if p.operation == "unsupported" and hint_op:
                p = p.model_copy(update={"operation": hint_op})
            p = _with_method(p, text)
            chk = validate_extraction(p, text)
            codes = [i.code for i in chk.issues]
            needs = vchk.needs_confirmation or chk.needs_confirmation
            hint = vchk.confirmation_hint or chk.confirmation_hint
    ex["problem"] = p.model_dump()
    ex["check"] = chk.model_dump()
    if "missing_object" in codes or not (p.matrices or p.vectors):
        return request_input(ctx, p.operation if p.operation != "unsupported" else hint_op, reason="missing_object")
    if needs:
        return confirm_matrix(ctx, p, text, hint)
    return from_problem(ctx, p, text)


def _with_method(p: ExtractedProblem, text: str) -> ExtractedProblem:
    """学生が書いた解き方（クラメル・逆行列を使って・余因子で など）を、読み取った問題に必ず入れる
    （LLM の書き出しが方法を落とすと、「クラメルの公式で解いて」を掃き出し法で解いていた：新しい 60 問）。"""
    from calc.parse_text import detect_method_hint

    hint = detect_method_hint(text or "")
    if hint and hint != p.method_hint and not (hint == "cofactor" and p.operation not in ("det", "inverse")):
        return p.model_copy(update={"method_hint": hint})
    return p


def confirm_matrix(ctx, p: ExtractedProblem, text: str, hint: str) -> dict:
    ctx.state["pending"] = {"type": "confirm_matrix", "problem": p.model_dump(), "input_text": text, "hint": hint}
    ctx.debug["route"] = "calc"
    ctx.debug["ambiguity"] = {"kind": "extraction_confirm", "hint": hint}
    body = f"次の行列の{op_ja(p.operation)}を求めます。読み取りに自信がないので、確かめさせてください。\n\n" \
           f"$${G.echo_latex(p)}$$\n\n{hint or '読み取った行列で合っていますか？'}"
    return ctx.response("confirm_matrix", body, echo=echo(p), options=list(CONFIRM_OPTIONS))


def confirm(ctx, ok: bool) -> dict:
    pend = ctx.state.get("pending") or {}
    p = ExtractedProblem.model_validate(pend["problem"])
    ctx.state["pending"] = None
    ctx.debug["extraction"] = {"confirmed": ok, "problem": pend["problem"]}
    if ok:
        return from_problem(ctx, p, None)
    return request_input(ctx, p.operation, reason="student_said_wrong",
                         text_md="下の行列の入力欄に、正しい行列を入れて送ってください（「1 2 / 3 4」のように書いても大丈夫です）。")


def _grid_rows(rows) -> list[list[str]]:
    return [[normalize_entry(str(x)) for x in row] for row in rows]


def grid_into_text(matrix: dict, text: str, pending: dict | None = None) -> str | None:
    """行列の入力欄の行列と一緒に、操作 1 つだけでない質問の文が来たら、行列を文の頭に書き込んだ質問にする
    （「A = [[1,0],[0,1],[1,1]] とする。A で (2,3,5) に移る点は？」）。文の中の行列は、ふつうの質問と同じ経路で読める。
    入力欄の行列だけで答える経路（from_grid）は、操作 1 つ（「逆行列」「A の行列式は？」）しか見ないので、
    「A で (2,3,5) に移る点は？」に「積を求める 2 つ目の行列がありません」と答えていた（2026-12-16）。
    書き込まないとき（操作を選んだ・入力待ちへの返事・文が無い・操作 1 つだけの短い文）は None。"""
    text = (text or "").strip()
    if not text or matrix.get("operation"):
        return None
    if (pending or {}).get("type") in ("request_input", "confirm_matrix", "choose_operation"):
        return None
    flat = re.sub(r"\s+", "", text)
    if len(detect_operations(text)) == 1 and len(flat) <= 20 and not re.search(r"[0-9０-９(（\[]", flat):
        return None
    rows = _grid_rows([["" if x is None else x for x in r] for r in (matrix.get("rows") or [])])
    if not rows or not rows[0] or len({len(r) for r in rows}) != 1:
        return None
    name = (matrix.get("name") or "A").strip() or "A"
    if not re.fullmatch(r"[A-Z]", name):
        return None   # チューターが文の中で名前として読むのは大文字 1 文字だけ
    if any(m.name == name or (m.name is None and len(m.matrix[0]) > 1) for m in scan(text).matrices):
        return None   # 文に同じ名前の行列、または名前を読めない行列（「Bを[[…]]として」）がある。別の名前・点（1 列）なら両方を渡す
    body = ",".join("[" + ",".join(x or "0" for x in r) + "]" for r in rows)  # 空のマスは 0（画面と同じ）
    return f"{name} = [{body}] とする。{text}"


_ONLY_MATRIX = re.compile(r"^\s*(?:([A-Z])\s*=\s*)?\[\s*\[[^\[\]]*\](?:\s*,\s*\[[^\[\]]*\])*\s*\]\s*[、，,。]?\s*$")


def only_matrix(text: str) -> dict | None:
    """文が行列 1 つだけ（「A = [[1,2],[3,4]]、」）なら、入力欄の行列と同じ形 {name, rows, operation}。ほかに言葉があれば None。"""
    m = _ONLY_MATRIX.match(text or "")
    if not m:
        return None
    sc = scan(text)
    if len(sc.matrices) != 1:
        return None
    return {"name": m.group(1) or "A", "rows": [[str(x) for x in r] for r in sc.matrices[0].matrix], "operation": None}


def from_grid(ctx, matrix: dict, text: str) -> dict:
    rows = _grid_rows(matrix.get("rows") or [])
    name = (matrix.get("name") or "A").strip() or "A"
    pend = ctx.state.get("pending") or {}
    op = matrix.get("operation") or (detect_operation(text) if text else None) \
        or (pend.get("operation") if pend.get("type") in ("request_input", "confirm_matrix") else None)
    if pend.get("type") == "confirm_matrix" and not op:
        op = (pend.get("problem") or {}).get("operation")
    if not rows or not rows[0]:
        return request_input(ctx, op, reason="empty_grid")
    if not op:
        return choose_operation(ctx, rows, name)
    # 読み取りの確認の途中に行列だけを直したときは、学生が指定した方法（「サラスで」など）も引き継ぐ
    prob = pend.get("problem") or {}
    hint = prob.get("method_hint") if pend.get("type") == "confirm_matrix" and prob.get("operation") == op else None
    if op == "solve" and len(rows[0]) >= 2:
        # 入力欄の連立方程式は拡大係数行列（最後の列が右辺）として受け取る（画面の選択肢も「拡大係数行列」）
        p = ExtractedProblem(operation=op, matrices={"Ab": rows}, source_text_span="", method_hint=hint)
    else:
        p = ExtractedProblem(operation=op, matrices={name: rows}, source_text_span="", method_hint=hint)
    ctx.state["pending"] = None
    chk = validate_extraction(p, None)
    ctx.debug["extraction"] = {"source": "grid", "problem": p.model_dump(), "check": chk.model_dump()}
    if any(i.code == "schema" for i in chk.issues):
        return request_input(ctx, op, reason="grid_schema",
                             text_md="成分を読めないところがありました。数（-2、3/4 など）で入れ直してもらえますか。")
    return from_problem(ctx, p, None)


def from_pending_text(ctx, text: str) -> dict | None:
    """入力待ち（request_input / choose_operation）のときの自由入力。行列が読めなければ None（新しい質問へ）。"""
    pend = ctx.state.get("pending") or {}
    if pend.get("type") == "choose_operation":
        if scan(text).matrices:
            return None   # 新しい行列が書いてある（入力欄の行列を付けて送った）→ 前の行列は使わず、ふつうの経路で
        op = detect_operation(text)
        if op:
            p = ExtractedProblem(operation=op, matrices={pend.get("name") or "A": pend["matrix"]})
            ctx.state["pending"] = None
            ctx.debug["extraction"] = {"source": "pending_matrix", "problem": p.model_dump()}
            return from_problem(ctx, p, None)
        return None
    op = pend.get("operation")
    if not op or op == "unsupported":
        return None
    sc = scan(text)
    if not sc.matrices and not sc.vectors:
        return None
    if detect_operation(text):
        return None   # 操作も書いてある → ふつうの経路で
    p = try_parse(f"{text} の{OP_WORD.get(op, '')}")
    if p is None and len(sc.matrices) == 1 and all(is_number(e) for r in sc.matrices[0].matrix for e in r):
        p = ExtractedProblem(operation=op, matrices={"A": sc.matrices[0].matrix},
                             source_text_span=text)
    if p is None:
        return None
    ctx.state["pending"] = None
    chk = validate_extraction(p, text)
    ctx.debug["extraction"] = {"source": "pending_text", "problem": p.model_dump(), "check": chk.model_dump()}
    if chk.needs_confirmation:
        return confirm_matrix(ctx, p, text, chk.confirmation_hint)
    return from_problem(ctx, p, text)


def _size(p) -> int | None:
    """出典を選ぶための大きさ（行列なら行数、ベクトルなら成分の数）。"""
    for m in (p.matrices or {}).values():
        if m:
            return len(m)
    for v in (p.vectors or {}).values():
        if v:
            return len(v)
    return None


def _calc_citations(ctx, op: str, special: str = "none", n: int | None = None) -> list[dict]:
    """同じ手順の例題・定理（操作と特別な場合で決める）。索引に無ければ検索で探す。"""
    from . import cite

    cites = cite.for_calc(op, special, n)
    ctx.debug["citations"] = {"source": "calc_map", "target": list(cite.calc_target(op, special, n)), "chosen": cites}
    if cites:
        return cites
    try:
        hit = ctx.retrieve(f"{op_ja(op)} 求め方 例題", top_k=3, decompose=False)
        return make_citations(hit["results"], "", max_items=1)
    except (Exception, LLMDownAbort) as exc:  # noqa: BLE001 - 出典が無くても計算の答えは返す
        ctx.debug.setdefault("warnings", []).append(f"calc citation retrieval failed: {type(exc).__name__}")
        return []


_OP_ADD_K = re.compile(r"^(\d+)行 \+ (\d+)行 × \(?([^()]+)\)?$")   # 行列式の掃き出しの書き方「2行 + 1行 × (−3)」


def _row_op(op: str):
    """行の操作の文字列 → (対象の行, 使う行, 倍数)（progress._op_parts と同じ形。「i行 + j行 × k」も読む）。"""
    from .progress import _num, _op_parts

    p = _op_parts(op)
    if p is not None:
        return p
    m = _OP_ADD_K.match(op.strip())
    if m:
        k = _num(m.group(3))
        return (int(m.group(1)), int(m.group(2)), k) if k is not None else None
    return None


def _nl(x) -> str:
    import sympy as sp

    t = sp.latex(x)
    # 和（k + 1、2 - k²/2）も括弧に入れる（a + k + 1 × y と読めた：2026-12-21 astra6.3 のレビュー）
    return f"\\left({t}\\right)" if (t.startswith("-") or "frac" in t or getattr(sp.sympify(x), "is_Add", False)) else t


def _rowv(row) -> str:
    import sympy as sp

    return "(" + ",\\ ".join(sp.latex(x) for x in row) + ")"


def _cells(exprs, values, useful) -> list[dict]:
    """行の操作の成分 1 つずつの式と値（「一緒に一手」で 1 成分だけを計算させる）。計算しても変わらない成分（0 を足す・掛ける）は外す。"""
    import sympy as sp

    return [{"col": j + 1, "expr": e, "value": sp.latex(v)} for j, (e, v, u) in enumerate(zip(exprs, values, useful)) if u]


def row_op_detail(before, ops, after) -> list[dict]:
    """掃き出しの段の、行の操作 1 つずつの成分の式（「2 行目 − 3 × 1 行目：(4 − 3×1, …) = (1, …)」）。
    1 段で 1 列ぶんの操作をまとめて行い、結果の行列だけを出していて、できない学生には引き算が追えなかった
    （2026-12-21 の手元の確認のあとの洗い出し）。順に当てはめた結果が段の after と合わないときは出さない（間違った式を見せない）。"""
    import sympy as sp

    from .progress import _mat

    M = _mat(before)
    A = _mat(after)
    if not M or not A or not ops:
        return []
    M = [list(r) for r in M]
    out = []
    for op in ops:
        p = _row_op(op)
        if p is None:
            return []
        i, j, k = p
        if not (1 <= i <= len(M)) or (j is not None and not (1 <= j <= len(M))) or k is None:
            return []
        i -= 1
        if k == "swap":
            j -= 1
            M[i], M[j] = M[j], M[i]
            out.append({"text": f"{op}：{i + 1} 行目と {j + 1} 行目を入れかえる", "expr": "", "value": ""})
            continue
        old_row = list(M[i])
        if j is None:  # スカラー倍
            new_row = [sp.nsimplify(x * k) for x in old_row]
            cells = [f"{_nl(x)} \\times {_nl(k)}" for x in old_row]
            out.append({"text": f"{op}：{i + 1} 行目の各成分に ${sp.latex(k)}$ を掛ける", "expr": "(" + ",\\ ".join(cells) + ")",
                        "value": _rowv(new_row), "cells": _cells(cells, new_row, [x != 0 for x in old_row])})
        else:
            j -= 1
            src = M[j]
            new_row = [sp.nsimplify(x + k * y) for x, y in zip(old_row, src)]
            neg = k < 0 if k.is_number else False
            mag = -k if neg else k
            sign = "-" if neg else "+"
            mul = "" if mag == 1 else f"{_nl(mag)} \\times "
            cells = [f"{sp.latex(x)} {sign} {mul}{_nl(y)}" for x, y in zip(old_row, src)]
            expr = "(" + ",\\ ".join(cells) + ")"
            how = f"{j + 1} 行目" + ("" if mag == 1 else f"の ${sp.latex(mag)}$ 倍")
            out.append({"text": f"{op}：{i + 1} 行目{'から' if neg else 'に'} {how}を{'引く' if neg else '足す'}（成分ごとに）",
                        "expr": expr, "value": _rowv(new_row), "cells": _cells(cells, new_row, [y != 0 for y in src])})
        M[i] = new_row
    try:
        same = len(M) == len(A) and all(sp.simplify(x - y) == 0 for r, s in zip(M, A) for x, y in zip(r, s))
    except Exception:  # noqa: BLE001
        same = False
    return out if same else []


def _steps_view(res: CalcResult) -> list[dict]:
    out = []
    for st in res.steps:
        if st.after:
            after = G.latex_matrix(st.after)
        elif st.value is not None:
            after = G._value_latex(st)
        else:
            after = ""
        view = {"id": st.id, "label": st.label, "ops": list(st.ops), "after_latex": after}
        detail = list(getattr(st, "detail", None) or [])
        if not detail:
            try:
                detail = row_op_detail(st.before, list(st.ops), st.after) if st.before and st.after and st.ops else []
            except Exception:  # noqa: BLE001 - 細かい段が作れなくても手順は出す
                detail = []
        if detail:
            view["detail"] = detail
        if getattr(st, "answer", False):
            view["answer"] = True
        out.append(view)
    return out


def from_problem(ctx, p: ExtractedProblem, input_text: str | None, *, with_check: bool = True,
                 mode: str = "normal", previous: str | None = None, res: CalcResult | None = None,
                 intro: str = "") -> dict:
    ctx.debug["route"] = "calc"
    if res is None:
        with ctx.timer("sympy"):
            res = ctx.deps.compute(p)
    ctx.debug["calc_result"] = res.model_dump()
    ex = EH.match(p)
    if ex is not None:  # 演習の問題：答えは出さずにヒントにとどめる
        return exercise_hint(ctx, p, res, ex)
    text, vinfo, tm = G.explain_calc(ctx.llm, p, res, mode=mode, previous=previous)
    ctx.add_time("generate", tm["generate"])
    ctx.add_time("verify", tm["verify"])
    ctx.debug["verify"] = vinfo
    notice = None
    if vinfo.get("fallback") and vinfo.get("reason") != "no_steps_template":
        notice = "説明文の数値を確かめきれなかったので、計算の手順をそのまま表示しています。"
    if intro:
        text = intro + "\n\n" + text
    cites = _calc_citations(ctx, p.operation, res.special_case, _size(p))
    cq_public = None
    if with_check:
        prev = ctx.state.get("check_q") or {}
        with ctx.timer("check_question"):
            cq = CQ.make_check_question(p, res, avoid=[prev["gold"]] if prev.get("gold") else None)
        ctx.state["check_q"] = cq
        cq_public = CQ.public_view(cq)
        ctx.debug["check_question"] = {k: v for k, v in (cq or {}).items() if k not in ("gold",)} if cq else None
    else:
        cq_public = CQ.public_view(ctx.state.get("check_q")) if mode != "normal" else None
    ctx.state["last_problem"] = {"problem": p.model_dump(), "result": res.model_dump()}
    ctx.state["last_answer"] = {"route": "calc", "text_md": text, "question": input_text or ""}
    chips = [c for c in CHIPS_ANSWER if not (mode == "detail" and c["id"] == "more_detail")
             and not (mode == "shorter" and c["id"] == "shorter")]
    # 図（固有値・2元の連立方程式）：手順の後ろの決まった位置に出す。前後の文はコードの定型文（モデルは使わない）
    figs = []
    try:
        from . import figplan as FP

        fplan = FP.for_calc(p, res)
        if fplan and f"T:{fplan['template']}" not in ctx.hidden_figures() and ctx.inline_figures():
            figs = [FP.public(fplan)]
            ctx.debug["figure_plan"] = {"template": fplan["template"], "where": "calc_after_steps"}
    except Exception as exc:  # noqa: BLE001 - 図が作れなくても計算の答えは返す
        ctx.debug.setdefault("warnings", []).append(f"calc figure failed: {type(exc).__name__}: {exc}"[:200])
    return ctx.response("answer", text, echo=echo(p), steps=_steps_view(res), check_question=cq_public,
                        chips=chips[:2], citations=cites, notice=notice, figures=figs)


# ---------------------------------------------------------------------------
# 演習の問題のヒント
# ---------------------------------------------------------------------------

def _hint_response(ctx, shown: int) -> dict:
    h = ctx.state["hint"]
    p = ExtractedProblem.model_validate(h["problem"])
    res = CalcResult.model_validate(h["result"])
    from . import step_help as SH
    from .turn import hint_count, hint_view_pair

    steps = _steps_view(res)
    # ふつうのヒント（預けた問題）と同じ見せ方にする：答えの段（固有値・U など）の手前で止め、その次は値を伏せた式だけ。
    # 前は「最後の段だけ隠す」で、固有値・固有ベクトル・U が見えた（2026-12-21 astra6.3 のレビュー）
    limit = hint_count(steps)
    shown = max(0, min(shown, limit))
    h["shown"] = shown
    view, view_full = hint_view_pair(steps, shown)
    pol = G._policy(res)
    method = pol[0] if pol else f"{op_ja(p.operation)}を教科書の手順で求めます"
    lines = []
    if shown <= 1:
        lines.append(f"これは{h['label']}の問題なので、答えは出さずにヒントを出します。")
        lines.append(f"**解き方の方針**：{method}。")
    if shown == 0:
        lines.append("この問題は手順が短いので、方針だけにします。自分で解いてみてください。")
    elif any(x.get("hidden") for x in view):
        lines.append("答えの段の式までを示します。値は伏せてあるので、式を計算して自分で仕上げてみてください。")
    elif shown < limit:
        lines.append(f"下に {shown} 段目までの手順を示します。続きは自分で解いてみてください。")
    else:
        lines.append(f"下に {shown} 段目までの手順を示します。ここから先は答えが出る段なので、自分で仕上げてみてください。")
    cq = ctx.state.get("check_q")
    if not (cq and cq.get("exercise") and cq.get("id") == h.get("cq_id")):
        cq = CQ.same_problem(p, res)
        ctx.state["check_q"] = cq
        h["cq_id"] = cq["id"] if cq else None
    chips = [{"id": "next_hint", "label": "次のヒント"}] if shown < limit else []
    ctx.debug["exercise_hint"] = {"exercise": h["exercise"], "shown": shown, "limit": limit, "steps": len(steps)}
    # 図・「もっと詳しく」・前の計算の続きは出さない（答えが見えてしまうため）。出典（教科書の例題）は出す
    ctx.state["last_problem"] = None
    ctx.state["last_answer"] = {"route": "exercise_hint", "text_md": "\n\n".join(lines), "question": h.get("question", "")}
    SH.record(ctx.state, view, view_full, echo(p))
    ctx.debug["step_view_set"] = True
    return ctx.response("answer", "\n\n".join(lines), echo=echo(p), steps=view,
                        check_question=CQ.public_view(cq), chips=chips,
                        citations=_calc_citations(ctx, p.operation, res.special_case, _size(p)))


def exercise_hint(ctx, p: ExtractedProblem, res: CalcResult, ex: dict) -> dict:
    ctx.state["hint"] = {"exercise": ex["id"], "label": ex["label"], "problem": p.model_dump(),
                         "result": res.model_dump(), "shown": 0}
    # 前に預けた問題（reveal_hold）は手放す。残すと、演習のヒントに前の問題の「答えを見る」が付き、押すと前の問題の答えと
    # 確認問題が出た（2026-12-21 astra6.3 の再レビュー）
    ctx.state["reveal_hold"] = None
    return _hint_response(ctx, 1)


def next_hint(ctx) -> dict:
    h = ctx.state.get("hint")
    if not h:
        return ctx.short("いまはヒントを出している問題がありません。")
    return _hint_response(ctx, int(h.get("shown", 0)) + 1)


def regenerate(ctx, mode: str) -> dict:
    lp = ctx.state.get("last_problem") or {}
    p = ExtractedProblem.model_validate(lp["problem"])
    res = CalcResult.model_validate(lp["result"])
    prev = (ctx.state.get("last_answer") or {}).get("text_md")
    return from_problem(ctx, p, None, with_check=False, mode=mode, previous=prev, res=res)


def show_solution(ctx) -> dict:
    cq = ctx.state.get("check_q")
    if not cq:
        return ctx.short("確認問題がまだ出ていません。行列を送ってもらえれば、計算して確認問題も出します。")
    if cq.get("exercise"):  # 演習の問題は解き方（答え）を出さない
        return next_hint(ctx)
    p = ExtractedProblem.model_validate(cq["problem"])
    cq["revealed"] = True
    resp = from_problem(ctx, p, None, with_check=False, intro="確認問題の解き方です。")
    resp["chips"] = [{"id": "next_problem", "label": "次の問題"}]
    return resp


def next_problem(ctx) -> dict:
    cq = ctx.state.get("check_q")
    base = cq["problem"] if cq else (ctx.state.get("last_problem") or {}).get("problem")
    if not base:
        return ctx.short("まだ問題がありません。行列を送ってもらえれば、計算して確認問題も出します。")
    p = ExtractedProblem.model_validate(base)
    with ctx.timer("sympy"):
        res = ctx.deps.compute(p)
    with ctx.timer("check_question"):
        new = CQ.make_check_question(p, res, avoid=[cq["gold"]] if cq else None,
                                     seed=(ctx.state.get("turn", 0) + 1) * 7919)
    if not new:
        return ctx.short("同じ形の類題を作れませんでした。別の行列で試してみてください。")
    ctx.state["check_q"] = new
    ctx.debug["route"] = "calc"
    ctx.debug["check_question"] = {k: v for k, v in new.items() if k != "gold"}
    return ctx.response("answer", "次の問題です。下の欄に答えを入れてください。",
                        check_question=CQ.public_view(new), chips=[])


def grade_answer(ctx, answer: str) -> dict:
    cq = ctx.state.get("check_q")
    ctx.debug["route"] = "check_answer"
    if not cq:
        return ctx.short("いまは確認問題が出ていません。質問や行列を送ってください。")
    with ctx.timer("sympy"):
        g = CQ.grade(cq, answer)
    ctx.debug["check"] = {"id": cq["id"], "answer_format": cq["answer_format"], "parsed": g.get("parsed"),
                          "correct": g["correct"]}
    chips = [{"id": "show_solution", "label": "解き方を見る"}, {"id": "next_problem", "label": "次の問題"}]
    if cq.get("exercise"):  # 演習の問題：解き方（答え）も類題も出さず、ヒントだけ
        h = ctx.state.get("hint") or {}
        from .turn import hint_count

        n_hint = hint_count(_steps_view(CalcResult.model_validate(h["result"]))) if h.get("result") else 0
        chips = [{"id": "next_hint", "label": "次のヒント"}] if h and h.get("shown", 0) < n_hint else []
    if g["correct"] is None:
        return ctx.response("check_result", g["point"], chips=chips, check_question=CQ.public_view(cq))
    cq["attempts"] = cq.get("attempts", 0) + 1
    if g["correct"]:
        cq["solved"] = True
        body = "**正解です。**" + g.get("why", "")
        if ctx.state.get("level_signal") != "ok":
            ctx.state["level_signal"] = "ok"
    elif cq.get("exercise"):
        body = g["point"] + "\nもう一度解いてみてください。" + ("「次のヒント」で手順をもう 1 段見られます。" if chips else "")
    else:
        body = g["point"] + "\nもう一度解いてみるか、「解き方を見る」で確かめてください。"
    # 間違えたときも欄を出し直す（欄が消えて、もう一度答える場所が無かった：2026-12-21 astra6.3）
    return ctx.response("check_result", body, chips=chips,
                        check_question=None if g["correct"] else CQ.public_view(cq))
