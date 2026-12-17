"""考えさせる呼び出し（thinking）を、呼び出しごとの考える量（reasoning_effort）で行う。

LLM.text の thinking=True は考える量を環境変数 TUTOR_REASONING_EFFORT（プロセス全体で 1 つ）から読む。説明を書く呼び出しは
low のまま、判定・書いたあとの確かめだけ別の量にしたいので、ここで呼び出しごとに渡す（同時に動く別スレッドの呼び出しに
影響させないため、環境変数を一時的に書きかえることはしない）。呼び出しの記録は LLM.calls に同じ形で残す。
"""
from __future__ import annotations

import json
import re
import time

from .llm import _extra_body, _find_any_json, _strip_think_only, task_tag

EFFORTS = ("low", "medium", "high", "xhigh")


def text(llm, task: str, system: str, user: str, *, effort: str | None = None, max_tokens: int = 12000,
         temperature: float = 0.2) -> str:
    """考えさせて書かせた本文（思考の部分を除く）。思考を reasoning_content で返すサーバーでも、本文の中に
    <think>…</think> で返すサーバーでも、本文だけを返す。上限まで考えて本文が無ければ ""。"""
    extra = _extra_body(None, thinking=True)
    if effort in EFFORTS:
        extra["chat_template_kwargs"] = {**extra["chat_template_kwargs"], "reasoning_effort": effort}
    t0 = time.monotonic()
    stream = llm.client.chat.completions.create(
        model=llm.model,
        messages=[{"role": "system", "content": task_tag(task) + system}, {"role": "user", "content": user}],
        temperature=temperature, max_tokens=max_tokens, stream=True, extra_body=extra)
    parts: list[str] = []
    for chunk in stream:
        if not getattr(chunk, "choices", None):
            continue
        delta = chunk.choices[0].delta
        if delta is not None and getattr(delta, "content", None):
            parts.append(delta.content)
    out = _strip_think_only("".join(parts))
    llm.calls.append({"task": task, "ms": int((time.monotonic() - t0) * 1000), "chars": len(out), "thinking": True,
                      "effort": effort or ""})
    return out


def json_obj(llm, task: str, system: str, user: str, **kw) -> dict | None:
    """考えさせたあと、本文の最後の JSON を読む。読めなければ None。"""
    raw = text(llm, task, system, user, **kw)
    return parse_json(raw) if raw.strip() else None


def parse_json(raw: str) -> dict | None:
    """JSON を読む。引用（quote）に回答の LaTeX（\\lambda、\\frac）がそのまま入ると JSON として壊れる
    （書いたあとの確かめの測定で、そのために読めない出力があった）ので、壊れた \\ を直してから読み直す。"""
    data = _find_any_json(raw)
    if data is not None:
        return data
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        obj = json.loads(_fix_backslashes(m.group(0)))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def items(raw: str, key: str) -> list[dict]:
    """JSON 全体が壊れていても（閉じ括弧が 1 つ多い など。確かめの測定で実際にあった）、key を持つ { } を 1 つずつ読む。"""
    t = _fix_backslashes(raw or "")
    dec = json.JSONDecoder()
    out, pos = [], 0
    while True:
        k = t.find("{", pos)
        if k < 0:
            return out
        try:
            obj, end = dec.raw_decode(t, k)
        except json.JSONDecodeError:
            pos = k + 1
            continue
        if isinstance(obj, dict) and key in obj:
            out.append(obj)
            pos = end
        else:
            pos = k + 1  # 外側の {"errors": …} が読めたときは中へ（呼ぶ側で全体を先に読んでいる）


def _fix_backslashes(s: str) -> str:
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        nxt = s[i + 1] if i + 1 < len(s) else ""
        after = s[i + 2] if i + 2 < len(s) else ""
        if nxt == "\\" or (nxt and nxt in '"/') or (nxt == "u" and re.match(r"[0-9a-fA-F]{4}", s[i + 2:i + 6])):
            out.append(c + nxt)
            i += 2
        elif nxt in "bfnrt" and not after.isalpha():
            out.append(c + nxt)  # 本当の改行・タブ
            i += 2
        else:
            out.append("\\\\")  # LaTeX の命令（\\frac・\\neq・\\lambda）：文字としての \\ にする
            i += 1
    return "".join(out)
