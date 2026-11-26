"""LLM calls for the direct and TIR methods (plus the oracle outputs used by --dry-run).

All calls are streamed (``stream=True``; the gateway requires it) and reuse the client settings
of ``tutor/core/deeprag_search.py`` (``make_llm_client`` / ``LLM_MODEL`` / ``LLM_EXTRA_BODY``),
imported lazily so the dataset code and the tests run without the gateway.
Nothing here prints or stores the API token.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from calc_gold import VAR_NAMES, independence_vectors, main_matrix, system_parts

PROMPT_VERSION = "calc_eval_prompts_v1"

ANSWER_FORMATS: dict[str, str] = {
    "det": '{"det": "値"}',
    "inverse": '{"inverse": [["a11","a12"],["a21","a22"]]}（逆行列が存在しなければ {"inverse": null}）',
    "solve": ('{"solution": {"type": "unique か none か infinite", "particular": ["未知数1の値", ...], '
              '"basis": [["方向ベクトル1の成分", ...], ...]}}（解がただ1つなら basis は []。解がなければ type を "none" にし、'
              'particular と basis は []。解が無数にあるなら particular に特殊解を1つ、basis に Ax=0 の解空間の基底を入れる。'
              '成分は問題文に出てくる未知数の順）'),
    "rank": '{"rank": 整数}',
    "rref": '{"rref": [["..",".."],["..",".."]]}（行基本変形で簡約化した行列）',
    "independence": '{"independent": true}（1次独立なら true、1次従属なら false）',
    "eigen": ('{"eigenvalues": {"固有値": 重複度, ...}, "eigenvectors": {"固有値": [["固有空間の基底ベクトルの成分", ...], ...], ...}}'
              '（eigenvectors は各固有値の固有空間の基底を全部）'),
    "diagonalize": '{"diagonalizable": true, "P": [[...]], "D": [[...]]}（P^{-1}AP = D。対角化できなければ {"diagonalizable": false}）',
    "power": '{"power": [[...]]}',
    "product": '{"product": [[...]]}',
    "transpose": '{"transpose": [[...]]}',
    "inner": '{"inner": "値"}',
    "cross": '{"cross": ["x成分", "y成分", "z成分"]}',
    "norm": '{"norm": "値"}',
}

NUMBER_RULES = ('数はすべて文字列で書く。分数は "-2/5"、根号は "sqrt(5)"、"4*sqrt(17)"、虚数単位は I（例 "1+2*I"）。'
                '小数で近似しない。')

DIRECT_SYSTEM = (
    "あなたは大学1年の線形代数の計算を正確に行うアシスタントです。学生の質問の計算をして答えてください。"
    "途中の計算は書いてよいが、最後の行に必ず「最終答え: 」に続けて JSON を1行で書くこと。"
)

TIR_SYSTEM = (
    "あなたは線形代数の計算を Python の sympy で正確に行うアシスタントです。"
    "学生の質問を解く Python コードを1つだけ ```python と ``` で囲んで書いてください。説明は不要です。"
    "コードは sympy で計算し（Rational など厳密な値を使う）、答えの dict を ans に入れて、最後に "
    "print('最終答え: ' + json.dumps(ans, ensure_ascii=False)) で1行だけ出力すること。"
    "dict の値は str() で文字列にする。ファイル・ネットワークは使えない。"
)


def direct_user_prompt(question: str, op: str) -> str:
    return f"質問: {question}\n\n最後の行の形式: 最終答え: {ANSWER_FORMATS[op]}\n{NUMBER_RULES}"


def tir_user_prompt(question: str, op: str) -> str:
    return f"質問: {question}\n\nans の形: {ANSWER_FORMATS[op]}\n{NUMBER_RULES}"


# ----------------------------------------------------------------------------- environment
def load_env_file(path: Path) -> list[str]:
    """Load KEY=VALUE lines into os.environ (existing variables win). Returns the keys set (never values)."""
    if not path.exists():
        return []
    keys = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            keys.append(k)
    return keys


def llm_settings() -> tuple[Any, str, dict]:
    """(client factory, default model, extra_body) from deeprag_search (lazy import)."""
    from deeprag_search import LLM_EXTRA_BODY, LLM_MODEL, make_llm_client

    return make_llm_client, LLM_MODEL, dict(LLM_EXTRA_BODY)


def strip_thinking(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"^.*?</think>", "", text, flags=re.S)
    return text.strip()


def stream_chat(client: Any, model: str, messages: list[dict], *, max_tokens: int, temperature: float,
                extra_body: dict) -> dict:
    t0 = time.perf_counter()
    ttft = None
    content: list[str] = []
    reasoning: list[str] = []
    finish = None
    stream = client.chat.completions.create(
        model=model, messages=messages, temperature=temperature, max_tokens=max_tokens,
        stream=True, extra_body=extra_body,
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        ch = chunk.choices[0]
        delta = ch.delta
        piece = getattr(delta, "content", None) if delta else None
        rpiece = (getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)) if delta else None
        if (piece or rpiece) and ttft is None:
            ttft = time.perf_counter() - t0
        if piece:
            content.append(piece)
        if rpiece:
            reasoning.append(rpiece)
        if ch.finish_reason:
            finish = ch.finish_reason
    raw = "".join(content)
    return {
        "text": strip_thinking(raw),
        "raw_len": len(raw),
        "reasoning_chars": len("".join(reasoning)),
        "finish_reason": finish,
        "latency_ms": int((time.perf_counter() - t0) * 1000),
        "ttft_ms": int(ttft * 1000) if ttft is not None else None,
    }


def direct_call(client: Any, model: str, question: str, op: str, *, think: bool, think_budget: int,
                base_extra: dict, answer_tokens: int = 4096) -> dict:
    extra = dict(base_extra)
    kwargs = dict(extra.get("chat_template_kwargs") or {})
    kwargs["enable_thinking"] = bool(think)
    extra["chat_template_kwargs"] = kwargs
    max_tokens = answer_tokens + (think_budget if think else 0)
    return stream_chat(client, model, [
        {"role": "system", "content": DIRECT_SYSTEM},
        {"role": "user", "content": direct_user_prompt(question, op)},
    ], max_tokens=max_tokens, temperature=0.0, extra_body=extra)


def tir_call(client: Any, model: str, question: str, op: str, *, base_extra: dict, max_tokens: int = 4096) -> dict:
    extra = dict(base_extra)
    kwargs = dict(extra.get("chat_template_kwargs") or {})
    kwargs["enable_thinking"] = False
    extra["chat_template_kwargs"] = kwargs
    return stream_chat(client, model, [
        {"role": "system", "content": TIR_SYSTEM},
        {"role": "user", "content": tir_user_prompt(question, op)},
    ], max_tokens=max_tokens, temperature=0.0, extra_body=extra)


def extract_code(text: str) -> str | None:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.S)
    if blocks:
        return max(blocks, key=len)
    if "import sympy" in text or "from sympy" in text:
        return text
    return None


# ----------------------------------------------------------------------------- dry-run oracles
def oracle_direct_text(gold_answer: dict) -> str:
    """What a perfect direct answer looks like (exercises the final-answer parser and compare)."""
    ans = {k: v for k, v in gold_answer.items() if k != "special_case"}
    return "（dry run: 参照解）\n最終答え: " + json.dumps(ans, ensure_ascii=False)


def oracle_tir_code(problem: dict) -> str:
    """sympy code a correct TIR answer could contain (exercises the sandbox and stdout parsing)."""
    op = problem["operation"]
    lines = ["import json", "from sympy import Matrix, Rational, sqrt, nsimplify, S", "def s(x):", "    return str(nsimplify(x))",
             "def m(M):", "    return [[s(M[i, j]) for j in range(M.cols)] for i in range(M.rows)]"]
    def mtx(rows):
        return "Matrix([" + ", ".join("[" + ", ".join(f"S('{x}')" for x in r) + "]" for r in rows) + "])"
    if op in ("det", "inverse", "rank", "rref", "transpose", "power", "eigen", "diagonalize"):
        a = main_matrix(problem)
        lines.append("A = " + mtx([[str(a[i, j]) for j in range(a.cols)] for i in range(a.rows)]))
    body = {
        "det": "ans = {'det': s(A.det())}",
        "inverse": "ans = {'inverse': m(A.inv())} if A.det() != 0 else {'inverse': None}",
        "rank": "ans = {'rank': A.rank()}",
        "rref": "ans = {'rref': m(A.rref()[0])}",
        "transpose": "ans = {'transpose': m(A.T)}",
        "power": f"ans = {{'power': m(A**{int((problem.get('params') or {}).get('n', 1))})}}",
        "eigen": ("ev = A.eigenvects()\n"
                  "ans = {'eigenvalues': {s(l): int(k) for l, k, _ in ev}, "
                  "'eigenvectors': {s(l): [[s(x) for x in v] for v in vs] for l, _, vs in ev}}"),
        "diagonalize": ("if A.is_diagonalizable():\n    P, D = A.diagonalize()\n"
                        "    ans = {'diagonalizable': True, 'P': m(P), 'D': m(D)}\n"
                        "else:\n    ans = {'diagonalizable': False}"),
    }
    if op in body:
        lines.append(body[op])
    elif op == "product":
        lines.append("A = " + mtx(problem["matrices"]["A"]))
        lines.append("B = " + mtx(problem["matrices"]["B"]))
        lines.append("ans = {'product': m(A*B)}")
    elif op == "solve":
        a, b = system_parts(problem)
        lines.append("A = " + mtx([[str(a[i, j]) for j in range(a.cols)] for i in range(a.rows)]))
        lines.append("b = " + mtx([[str(x)] for x in b]))
        lines.append(
            "aug = A.row_join(b)\n"
            "if A.rank() < aug.rank():\n    ans = {'solution': {'type': 'none', 'particular': [], 'basis': []}}\n"
            "else:\n    sol, params = A.gauss_jordan_solve(b)\n    part = sol.subs({p: 0 for p in params})\n"
            "    basis = [[s(x) for x in v] for v in A.nullspace()]\n"
            "    ans = {'solution': {'type': 'unique' if not basis else 'infinite', 'particular': [s(x) for x in part], 'basis': basis}}")
    elif op == "independence":
        vs = independence_vectors(problem)
        lines.append("V = Matrix.hstack(*[" + ", ".join(mtx([[str(x)] for x in v]) for v in vs) + "])")
        lines.append(f"ans = {{'independent': V.rank() == {len(vs)}}}")
    elif op in ("inner", "cross", "norm"):
        vecs = problem["vectors"]
        lines.append("a = " + mtx([[str(x)] for x in vecs["a"]]))
        if op != "norm":
            lines.append("b = " + mtx([[str(x)] for x in vecs["b"]]))
        lines.append({"inner": "ans = {'inner': s(a.dot(b))}",
                      "cross": "ans = {'cross': [s(x) for x in a.cross(b)]}",
                      "norm": "ans = {'norm': s(sqrt(a.dot(a)))}"}[op])
    lines.append("print('最終答え: ' + json.dumps(ans, ensure_ascii=False))")
    return "\n".join(lines) + "\n"


__all__ = [
    "ANSWER_FORMATS", "PROMPT_VERSION", "VAR_NAMES", "direct_call", "extract_code", "llm_settings",
    "load_env_file", "oracle_direct_text", "oracle_tir_code", "stream_chat", "tir_call",
]
