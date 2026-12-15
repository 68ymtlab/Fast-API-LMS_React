"""M6 回答の生成（設計書 7章）：計算の説明（プレースホルダ）と、概念・手順・理由の回答。"""
from __future__ import annotations

import os
import re
import time

import sympy as sp

from calc._common import parse_entry
from calc.schema import CalcResult, ExtractedProblem

from . import calc_text as CT
from . import prompts_v2 as P
from .verify import (
    PLACEHOLDER_RE,
    allowed_set,
    char_count,
    check_numbers,
    cut_to_limit,
    numbers_in_text,
    remove_forbidden,
)

# 回答の長さ：書く前の指示で 500〜800 字を目安にし、超えたときの書き直しは 900 字から（上限だけ下げると書き直しが増えて遅くなる）
CHAR_LIMIT = 900
DETAIL_LIMIT = 1100  # 「もっと詳しく」の書き直し
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
OP_JA = {
    "det": "行列式", "inverse": "逆行列", "solve": "連立1次方程式の解", "rank": "rank（階数）",
    "rref": "掃き出し法の結果", "eigen": "固有値・固有ベクトル", "diagonalize": "対角化", "power": "累乗",
    "product": "積", "transpose": "転置", "independence": "1次独立・従属", "inner": "内積", "cross": "外積",
    "norm": "大きさ（ノルム）", "lu": "LU 分解", "gram_schmidt": "グラム・シュミットの直交化",
    "cayley_hamilton": "ケイリー・ハミルトンの定理の確かめ", "jordan": "ジョルダン標準形", "unsupported": "（未対応の操作）",
}
SPECIAL_JA = {
    "none": "ふつうの場合", "no_inverse": "逆行列がない（det = 0）", "no_solution": "解がない",
    "infinite_solutions": "解が無数にある", "not_square": "正方行列でない（定義されない）",
    "not_diagonalizable": "対角化できない", "complex_eigen": "固有値が複素数", "not_factorable": "有理数の範囲で因数分解できない（近似）",
    "too_large": "大きすぎて手順を出さない", "timeout": "時間内に計算が終わらない", "unsupported": "未対応",
    "needs_pivoting": "行の入れ替えが要るので、そのままでは LU 分解できない", "not_independent": "1次独立でない（直交化できない）",
}

_LAM = sp.Symbol("lambda")


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------

def latex_entry(s) -> str:
    s = str(s)
    if re.search(r"(?<![A-Za-z])I(?![A-Za-z])", s):
        # sympy の虚数単位は文字列で「I」。そのまま読むと文字の I になり、画面に大文字の I（単位行列と紛らわしい）が出た
        # （LMS の確認：[[0,1],[-1,0]] の固有ベクトルの手順の行列）
        try:
            return sp.latex(sp.sympify(s.replace("−", "-"), locals={"I": sp.I}))
        except Exception:  # noqa: BLE001
            pass
    try:
        return sp.latex(parse_entry(s))
    except Exception:  # noqa: BLE001
        pass
    try:
        expr = sp.sympify(s.replace("λ", "lam").replace("−", "-"), locals={"lam": _LAM, "I": sp.I})
        return sp.latex(expr)
    except Exception:  # noqa: BLE001
        return f"\\text{{{s}}}"


def latex_matrix(M) -> str:
    rows = [" & ".join(latex_entry(x) for x in row) for row in M]
    return "\\begin{pmatrix}" + " \\\\ ".join(rows) + "\\end{pmatrix}"


def latex_vector(v) -> str:
    return "\\begin{pmatrix}" + " \\\\ ".join(latex_entry(x) for x in v) + "\\end{pmatrix}"


def echo_latex(p: ExtractedProblem) -> str:
    parts = []
    for k, M in p.matrices.items():
        if k == "vectors":
            parts.append(",\\ ".join(f"\\boldsymbol{{a}}_{{{i + 1}}} = {latex_vector(v)}" for i, v in enumerate(M)))
        elif k == "Ab":
            parts.append(f"(A\\,|\\,\\boldsymbol{{b}}) = {latex_matrix(M)}")
        else:
            parts.append(f"{k} = {latex_matrix(M)}")
    for k, v in p.vectors.items():
        parts.append(f"\\boldsymbol{{{k}}} = {latex_vector(v)}")
    if p.params.get("n"):
        parts.append(f"n = {p.params['n']}")
    return ",\\quad ".join(parts)


def _value_latex(st) -> str:
    if st.latex:
        return st.latex.replace("λ", "\\lambda ")
    if st.value is None:
        return ""
    s = latex_entry(st.value)
    return s


# ---------------------------------------------------------------------------
# プレースホルダ
# ---------------------------------------------------------------------------

def placeholders(problem: ExtractedProblem, res: CalcResult) -> dict[str, tuple[str, str]]:
    """名前 → (中身, 種類)。種類は matrix（別行の数式）/ math（行内の数式）/ text（文）。"""
    ph: dict[str, tuple[str, str]] = {}
    for k, M in problem.matrices.items():
        if k == "vectors":
            ph["vectors"] = (",\\ ".join(f"\\boldsymbol{{a}}_{{{i + 1}}} = {latex_vector(v)}" for i, v in enumerate(M)), "matrix")
        else:
            ph[k] = (latex_matrix(M), "matrix")
    for k, v in problem.vectors.items():
        ph[k if k not in ph else f"vec_{k}"] = (latex_vector(v), "matrix")
    # 連立方程式では係数行列 {{A}} と拡大係数行列を取り違えた（「拡大係数行列 (1 2 / 2 4)」：比較 5 回目）。拡大係数行列も渡す
    if problem.operation == "solve" and "Ab" not in ph and problem.matrices.get("A") and problem.vectors.get("b"):
        A, b = problem.matrices["A"], problem.vectors["b"]
        if len(A) == len(b):
            ph["Ab"] = (latex_matrix([list(r) + [x] for r, x in zip(A, b)]), "matrix")
    for st in res.steps:
        if st.before:
            ph[f"{st.id}.before"] = (latex_matrix(st.before), "matrix")
        if st.after:
            ph[f"{st.id}.after"] = (latex_matrix(st.after), "matrix")
        if st.value is not None:
            if st.latex or re.fullmatch(r"[-0-9/λ*+ ().√a-zA-Z^]+", st.value or ""):
                ph[f"{st.id}.value"] = (_value_latex(st), "math")
            else:
                ph[f"{st.id}.value"] = (st.value, "text")
        if st.ops:
            ph[f"{st.id}.ops"] = ("、".join(st.ops), "text")
    if res.answer_latex:
        ph["answer"] = (res.answer_latex, "math")
    else:
        ph["answer"] = (res.answer, "text")
    if res.answer_latex and "matrix" in res.answer_latex and res.special_case == "none":
        ph["answer_text"] = (res.answer_latex, "math")  # 行列の答えは「[(1, 0, 0), …]」の文字列にしない（LU 分解：2026-12-15）
    else:
        ph["answer_text"] = (res.answer, "text")
    checks = _human_checks(res)
    # 検算は完結した文にする（「答えは −2 です。1行目で余因子展開しても −2。」のように切れた文にならないように）
    def _sent(c: str) -> str:
        # 「…しても 0」のように値で終わるなら「になります」を足す。「…成り立つ」「…になる」のように文で終わるならそのまま
        return c if re.search(r"(?:る|つ|た|い|す|ます)$", c) else f"{c} になります"

    ph["check"] = ("（検算：" + "。".join(_sent(c) for c in checks[:2]) + "。）", "text") if checks else ("", "text")
    return ph


def _human_checks(res) -> list[str]:
    """Checks worth showing a learner (drop internal sympy cross-checks such as 'Matrix.det() = 0')."""
    out = []
    for c in res.checks:
        if not (c.ok and c.detail) or str(c.method).startswith("sympy") or "Matrix." in c.detail:
            continue
        if c.method == "running_factor":  # 余因子展開の検算と並べると、同じ展開のように読めた（監査）。学生には要らない
            continue
        out.append(c.detail.rstrip("。"))
    return out


_TOKEN_RE = re.compile(r"\\\$|\$\$|\$|\{\{\s*[A-Za-z_][\w.]*\s*\}\}")


def render(text: str, ph: dict[str, tuple[str, str]]) -> tuple[str, list[str]]:
    """プレースホルダを値で埋める。数式の中か外かを見て、$ の付け方を変える。未定義の名前を返す。"""
    unknown: list[str] = []
    out: list[str] = []
    pos = 0
    display = inline = False
    for m in _TOKEN_RE.finditer(text):
        out.append(text[pos:m.start()])
        tok = m.group(0)
        pos = m.end()
        if tok == "\\$":
            out.append(tok)
        elif tok == "$$":
            display = not display
            out.append(tok)
        elif tok == "$":
            inline = not inline
            out.append(tok)
        else:
            name = PLACEHOLDER_RE.fullmatch(tok).group(1)
            if name not in ph:
                unknown.append(name)
                out.append("")
                continue
            val, kind = ph[name]
            in_math = display or inline
            if in_math:
                out.append(f"\\text{{{val}}}" if kind == "text" else val)
            elif kind == "text":
                out.append(val)
            elif kind == "matrix":
                line_start = text.rfind("\n", 0, m.start()) + 1
                line_end = text.find("\n", m.end())
                line = text[line_start: len(text) if line_end < 0 else line_end]
                alone = PLACEHOLDER_RE.sub("", line).strip(" *:：-→=") == ""
                out.append(f"$${val}$$" if alone else f"${val}$")
            else:
                out.append(f"${val}$")
    out.append(text[pos:])
    rendered = "".join(out)
    rendered = re.sub(r"。{2,}", "。", rendered)
    rendered = re.sub(r"(?m)^\s*(?:検算|確認)\s*[:：]?\s*(?:として)?[、,]?\s*$\n?", "", rendered)
    rendered = re.sub(r"\$\$\s*\$\$", "", rendered)
    # 答えを言い直すだけの文（「これは行列 … の固有値と固有ベクトルを求めた結果です。」）はモデルに禁じても出るので消す（比較 5 回目）
    rendered = re.sub(r"これは[^。\n]{0,160}?(?:求めた|計算した|解いた|した)結果です。[ \t]*", "", rendered)
    return rendered, unknown


# ---------------------------------------------------------------------------
# 計算の説明
# ---------------------------------------------------------------------------

def _step_lines(res: CalcResult, ph: dict) -> list[str]:
    lines = []
    for i, st in enumerate(res.steps):
        mark = CIRCLED[i] if i < len(CIRCLED) else f"({i + 1})"
        bits = [f"{mark} [{st.id}] {st.label}"]
        if st.ops:
            bits.append(f"変形: {{{{{st.id}.ops}}}}（中身: {'、'.join(st.ops)}）")
        if f"{st.id}.after" in ph:
            bits.append(f"結果の行列: {{{{{st.id}.after}}}}")
        if f"{st.id}.value" in ph:
            bits.append(f"値: {{{{{st.id}.value}}}}（中身: {st.value}）")
        lines.append(" / ".join(bits))
    return lines


def calc_allowed(problem: ExtractedProblem, res: CalcResult) -> set[str]:
    vals = list(res.allowed_values)
    for st in res.steps:
        vals.append(st.label)
        vals.extend(st.ops)
    vals.append(res.answer)
    for c in res.checks:
        vals.append(c.detail)
    for M in problem.matrices.values():
        for row in M:
            vals.extend(row if isinstance(row, list) else [row])
    for v in problem.vectors.values():
        vals.extend(v)
    vals.extend(problem.params.values())
    return allowed_set(vals)


def deterministic_calc_text(problem: ExtractedProblem, res: CalcResult) -> str:
    """LLM を通さない定型文（手順をそのまま並べる）。検証に2回失敗したときの差し替え。"""
    op_ja = OP_JA.get(res.operation, res.operation)
    lines = [f"次の{op_ja}を求めます。", "", f"$${echo_latex(problem)}$$", ""]
    for i, st in enumerate(res.steps):
        mark = CIRCLED[i] if i < len(CIRCLED) else f"({i + 1})"
        lines.append(f"**{mark} {st.label}**")
        if st.ops:
            lines.append("、".join(st.ops))
        if st.after:
            lines += ["", f"$${latex_matrix(st.after)}$$"]
        elif st.value is not None and st.value not in "".join(st.ops):
            v = _value_latex(st)
            lines.append(f"$${v}$$" if v and not v.startswith("\\text") else st.value)
        lines.append("")
    if res.answer_latex and res.special_case == "none":
        lines.append(f"**答え**　${res.answer_latex}$")
    else:
        lines.append(f"**答え**　{res.answer}")
    checks = _human_checks(res)
    if checks:
        lines += ["", "検算：" + "。".join(checks[:2]) + "。"]
    return "\n".join(lines).strip()


# 計算エンジンが使った方法ごとの「方針の1文」。モデルに任せると、手順と違う方法（上三角行列など）を方針に書いた
METHOD_POLICY = {
    ("det", "textbook"): ("1列目の (1,1) 以外を0にして次数を下げることを繰り返し、2次の行列式まで下げて計算する"
                          "（教科書の行列式の計算法）", "三角"),
    ("det", "triangular"): ("行基本変形で上三角行列にして、対角成分の積を求める", None),
    ("det", "sarrus"): ("サラスの方法で計算する", None),
}


def _policy(res: CalcResult) -> tuple[str, str | None] | None:
    method = (res.structured or {}).get("method") if isinstance(res.structured, dict) else None
    return METHOD_POLICY.get((res.operation, method))


def explain_calc(llm, problem: ExtractedProblem, res: CalcResult, *, mode: str = "normal",
                 previous: str | None = None) -> tuple[str, dict, dict]:
    """(text_md, verify_info, timings)。数の照合に2回失敗したら定型文に差し替える。"""
    timings = {"generate": 0, "verify": 0}
    ph = placeholders(problem, res)
    allowed = calc_allowed(problem, res)
    info: dict = {"attempts": [], "regenerations": 0, "fallback": False, "shortened": False,
                  "allowed_count": len(allowed)}
    if not res.steps:
        text = deterministic_calc_text(problem, res)
        info.update(ok=True, reason="no_steps_template", fallback=True)
        return text, info, timings
    # ふつうの説明は、モデルを通さずコードで組み立てる（モデルが書く「なぜその操作か」から誤りが出ていた：比較 8 回目）。
    # TUTOR_CALC_TEXT=llm で前のやり方に戻せる。「もっと詳しく」「短く」はモデルが書き直す
    if mode == "normal" and os.environ.get("TUTOR_CALC_TEXT", "composed") != "llm" and CT.supported(res):
        info.update(ok=True, reason="composed", composed=True, char_count=char_count(CT.compose(problem, res, ph)))
        return CT.compose(problem, res, ph), info, timings

    step_lines = _step_lines(res, ph)
    # 検算の文はモデルに書かせない（自分の文の中に組み込んで崩す：「検算として、（検算：…）を確認してください」）。
    # 確かめに通った説明の最後に、コードが 1 回だけ付ける
    check_text = ph.get("check", ("", "text"))[0]
    names = sorted(n for n in ph if n != "check")
    extra = ""
    if mode == "detail":
        extra = P.DETAIL_INSTRUCTION
    elif mode == "shorter":
        extra = P.SHORTER_INSTRUCTION
    if previous and mode != "normal":
        extra += "\n\n直前の説明（プレースホルダは同じものを使うこと）:\n" + previous
    pol = _policy(res)
    if pol:
        extra += (f"\n\n方針の1文は、手順で使った方法をそのまま言う：「{pol[0]}」。"
                  "手順に無い方法の名前を方針や説明に書かない。")
    user = P.calc_user(OP_JA.get(res.operation, res.operation), SPECIAL_JA.get(res.special_case, res.special_case),
                       res.answer, step_lines, [f"{{{{{n}}}}}" for n in names], extra)

    raw = None
    for attempt in range(2):
        t0 = time.monotonic()
        raw = llm.text("calc_explain", P.CALC_SYSTEM, user, max_tokens=1400, temperature=0.2)
        timings["generate"] += int((time.monotonic() - t0) * 1000)
        t0 = time.monotonic()
        raw, forbidden = remove_forbidden(raw)
        chk = check_numbers(raw, allowed)
        rendered, unknown = render(raw, ph)
        n_chars = char_count(rendered)
        ok = chk["ok"] and not unknown and bool(raw.strip())
        if pol and pol[1] and pol[1] in raw:  # 手順と違う方法の名前（例：教科書の方法なのに「三角行列」）
            ok = False
            unknown = unknown + [f"方法の名前「{pol[1]}…」は手順に無い"]
        timings["verify"] += int((time.monotonic() - t0) * 1000)
        info["attempts"].append({"numbers_found": chk["numbers_found"], "not_allowed": chk["not_allowed"],
                                 "unknown_placeholders": unknown, "forbidden": forbidden, "char_count": n_chars,
                                 "ok": ok})
        if ok and n_chars > CHAR_LIMIT and not info["shortened"]:
            info["shortened"] = True
            t0 = time.monotonic()
            raw2 = llm.text("shorten", P.REWRITE_SYSTEM,
                            P.rewrite_user(raw, P.SHORTEN_INSTRUCTION.format(limit=CHAR_LIMIT - 100)), max_tokens=1400)
            timings["generate"] += int((time.monotonic() - t0) * 1000)
            chk2 = check_numbers(raw2, allowed)
            r2, unk2 = render(raw2, ph)
            if chk2["ok"] and not unk2 and char_count(r2) <= CHAR_LIMIT:
                rendered, n_chars = r2, char_count(r2)
            else:
                # 短縮に失敗しても、検算を通った元の説明は捨てない（段落の切れ目で上限に収める）
                rendered = cut_to_limit(rendered, CHAR_LIMIT)
                n_chars = char_count(rendered)
                info["attempts"].append({"numbers_found": chk2["numbers_found"], "not_allowed": chk2["not_allowed"],
                                         "unknown_placeholders": unk2, "char_count": char_count(r2), "ok": False,
                                         "note": "shorten_failed_kept_original_cut"})
        if ok:
            info.update(ok=True, numbers_found=chk["numbers_found"], not_allowed=[], char_count=n_chars)
            if check_text and check_text not in rendered:
                rendered = rendered.rstrip() + "\n\n" + check_text
            return rendered, info, timings
        if attempt == 0:
            info["regenerations"] += 1
            bad = chk["not_allowed"] + [f"{{{{{u}}}}}" for u in unknown]
            user = user + "\n\n" + P.FIX_NUMBERS_INSTRUCTION.format(bad="、".join(bad) or "（なし）")
    info.update(ok=False, fallback=True, not_allowed=info["attempts"][-1]["not_allowed"])
    return deterministic_calc_text(problem, res), info, timings


# ---------------------------------------------------------------------------
# 概念・手順・理由（テンプレート A / B / C）
# ---------------------------------------------------------------------------

def enforce_length(llm, text: str, *, context: str = "", limit: int = CHAR_LIMIT) -> tuple[str, dict]:
    info = {"initial_chars": char_count(text), "shorten_calls": 0, "cut": False}
    if info["initial_chars"] <= limit:
        info["final_chars"] = info["initial_chars"]
        return text, info
    info["shorten_calls"] = 1
    text2 = llm.text("shorten", P.REWRITE_SYSTEM,
                     P.rewrite_user(text, P.SHORTEN_INSTRUCTION.format(limit=limit - 100)), max_tokens=1600)
    text2, _ = remove_forbidden(text2)
    if text2.strip() and char_count(text2) <= limit:
        info["final_chars"] = char_count(text2)
        return text2, info
    base = text2 if text2.strip() else text
    cut = cut_to_limit(base, limit)
    info["cut"] = True
    info["final_chars"] = char_count(cut)
    return cut, info


THINK_DEADLINE_S = float(os.environ.get("TUTOR_THINK_DEADLINE", "90"))  # 考えさせて書くときの待ちの上限（秒）


def _think_for(mode: str) -> bool:
    """説明を書くときに考えさせるか。TUTOR_THINK_ANSWER：0（既定・考えさせない）／ none（教科書に答えが無いときだけ）／
    nonfull（教科書に一部だけ・無いとき）／ all（いつも）。教科書という手すりが無いときほど誤りが多かった（3 つ目の 60 問）。"""
    # 既定は nonfull（2026-12-01 決定）：3 つ目の 60 問の説明 36 問で、考えさせると誤りなし 11 → 21。教科書が見つからなかった 8 問では
    # 重大な誤り 3 → 1。ただし 1 回答 26 秒 → 136 秒になるので、教科書に答えがあるときは考えさせない
    opt = os.environ.get("TUTOR_THINK_ANSWER", "nonfull")
    return opt == "all" or (opt == "nonfull" and mode in ("none", "partial")) or (opt == "none" and mode == "none")


REVISE_NOTE = ("\n\n前に書いた下書き（考えて書いたもの）:\n{draft}\n\n"
               "この下書きを、上の指示のうち確かめで見つかった点（数を書かない・用語・図の使い方 など）だけ直して、回答全体を出力する。"
               "下書きの説明の内容・結論・順序は変えない。")


def answer_text(llm, route: str, question: str, context: str, sections: list[str], *,
                extra: str = "", mode: str = "full", missing: str = "", on_delta=None,
                previous: str | None = None, no_think: bool = False, strict=None) -> tuple[str, dict]:
    """strict：聞かれたことだけに答える回答の部分（strict_answer.parts()、空なら従来どおり）。mode は教科書に答えがあるかの判定（full / partial / none）。温度は 0（同じ抜粋で回ごとに方法が変わるのを防ぐ）。
    previous：考えて書いた下書きを、確かめの指摘だけ直す（書き直しでもう一度考えさせると、1 回答が 2〜3 分かかった）。"""
    from .cite import split_refs

    think = _think_for(mode) and not previous and not no_think
    system, user = P.answer_system(route, mode, missing, strict), P.answer_user(question, context, sections, extra, mode=mode)
    if previous:
        user += REVISE_NOTE.format(draft=previous)
    raw = llm.text(f"answer_{route}", system, user, max_tokens=8000 if think else 1600, temperature=0.0, on_delta=on_delta,
                   thinking=think, think_deadline_s=THINK_DEADLINE_S if think else None)
    think_timeout = think and not raw.strip()
    if think_timeout:
        # 考えるのに時間がかかりすぎた（4 つ目の 60 問で最長 404 秒）：考えさせずに書き直す
        raw = llm.text(f"answer_{route}", system, user, max_tokens=1600, temperature=0.0, on_delta=on_delta)
    keep = bool(strict)  # strict：つなぎの文の根拠の印を残す（strict_answer.bridge が読む）
    raw, refs = split_refs(raw, keep_tags=keep)
    cleaned, forbidden = remove_forbidden(raw)
    text, length = enforce_length(llm, cleaned, context=context)
    text, _ = split_refs(text, keep_tags=keep)
    return text, {"forbidden_removed": forbidden, "length": length, "refs": refs, "thinking": think, "think_timeout": think_timeout,
                  "numbers_logged": numbers_in_text(text)[:40], "char_count": char_count(text)}


def rewrite_text(llm, previous: str, mode: str, context: str = "", extra: str = "") -> tuple[str, dict]:
    instr = P.DETAIL_INSTRUCTION if mode == "detail" else P.SHORTER_INSTRUCTION
    if extra:
        instr = instr + "\n" + extra
    from .cite import split_refs

    raw = llm.text(f"rewrite_{mode}", P.REWRITE_SYSTEM, P.rewrite_user(previous, instr, context[:3000]),
                   max_tokens=1600, temperature=0.3)
    raw, _ = split_refs(raw)
    cleaned, forbidden = remove_forbidden(raw)
    text, length = enforce_length(llm, cleaned, context=context,
                                  limit=DETAIL_LIMIT if mode == "detail" else CHAR_LIMIT)
    return text, {"forbidden_removed": forbidden, "length": length, "char_count": char_count(text),
                  "numbers_logged": numbers_in_text(text)[:40]}
