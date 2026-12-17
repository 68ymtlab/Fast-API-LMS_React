"""v2 の LLM 呼び出し（すべて stream=True・thinking なし）。

tutor_session._chat_json と同じ呼び方：ゲートウェイがストリームを強制するので stream=True、
LLM_EXTRA_BODY（enable_thinking=False）、構造が必要な呼び出しは response_format（json_schema）で拘束する。
各呼び出しの system の先頭に `<!-- task:NAME -->` を付ける（ログとテストの偽 LLM が用途を見分けるため）。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from calc.extract_llm import find_json_object, strip_thinking


def task_tag(name: str) -> str:
    return f"<!-- task:{name} -->\n"


def default_client():
    from deeprag_search import llm_client

    return llm_client


def default_model() -> str:
    from deeprag_search import LLM_MODEL

    return LLM_MODEL


def _extra_body(response_format: dict | None, thinking: bool = False) -> dict[str, Any]:
    try:
        from deeprag_search import LLM_EXTRA_BODY
        extra = dict(LLM_EXTRA_BODY)
    except Exception:  # noqa: BLE001 - 依存が読めない環境（テスト）でも thinking は切る
        extra = {"chat_template_kwargs": {"enable_thinking": False}}
    extra.setdefault("chat_template_kwargs", {"enable_thinking": False})
    if thinking:  # 考える設定（誤りの確認など、時間をかけてよい仕事だけ）
        extra["chat_template_kwargs"] = {**extra["chat_template_kwargs"], "enable_thinking": True}
        # 考える量（Qwen3.8 系の reasoning_effort：low / medium / xhigh）。ゲートウェイは OpenAI の reasoning_effort 引数を
        # 通さない（400）ので、テンプレートの引数で渡す。未設定ならモデルの既定
        effort = os.environ.get("TUTOR_REASONING_EFFORT", "").strip()
        if effort:
            extra["chat_template_kwargs"]["reasoning_effort"] = effort
    if response_format is not None:
        extra["response_format"] = response_format
    return extra


def json_schema_format(name: str, schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}


class LLM:
    """client と model をまとめ、呼び出しの記録（debug 用）を持つ。"""

    def __init__(self, client=None, model: str | None = None):
        self._client = client
        self._model = model
        self.calls: list[dict] = []

    @property
    def client(self):
        if self._client is None:
            self._client = default_client()
        return self._client

    @property
    def model(self) -> str:
        if self._model is None:
            self._model = default_model()
        return self._model

    def text(self, task: str, system: str, user: str, *, max_tokens: int = 1200,
             temperature: float = 0.2, response_format: dict | None = None, on_delta=None,
             thinking: bool = False, think_deadline_s: float | None = None) -> str:
        """on_delta: 書いている途中の本文（思考の部分を除いた、その時点までの全文）を受け取る関数。0.25 秒ごとに呼ぶ。
        think_deadline_s: 考えさせるとき、この秒数を過ぎても本文が始まらなければ打ち切って "" を返す（呼ぶ側が考えさせずに書き直す）。"""
        # 測定用：指定した呼び出し（"all" ならすべて）でも考えさせる（問いの分解・確かめなど、説明以外の呼び出しの誤りを調べるため）
        think_tasks = os.environ.get("TUTOR_THINK_TASKS", "").strip()
        if think_tasks and not thinking and (think_tasks == "all" or task in {t.strip() for t in think_tasks.split(",")}):
            thinking = True
            max_tokens = max(max_tokens, 8000)
        t0 = time.monotonic()
        stream = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": task_tag(task) + system},
                      {"role": "user", "content": user}],
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            extra_body=_extra_body(response_format, thinking),
        )
        parts: list[str] = []
        last_emit = 0.0
        reasoning_seen = False  # 思考を別の欄（reasoning_content）で返すサーバーか（このとき本文の欄は回答だけ）
        for chunk in stream:
            if think_deadline_s and time.monotonic() - t0 > think_deadline_s and not (
                    (reasoning_seen and "".join(parts).strip()) or _answer_started("".join(parts), thinking)):
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass
                self.calls.append({"task": task, "ms": int((time.monotonic() - t0) * 1000), "chars": 0, "think_timeout": True})
                return ""
            if not getattr(chunk, "choices", None):
                continue
            delta = chunk.choices[0].delta
            if delta is not None and not reasoning_seen and _reasoning_text(delta):
                reasoning_seen = True
            if delta is not None and getattr(delta, "content", None):
                parts.append(delta.content)
                if on_delta is not None and time.monotonic() - last_emit >= 0.25:
                    last_emit = time.monotonic()
                    _emit_draft(on_delta, "".join(parts))
        out = strip_thinking("".join(parts)) if response_format is not None else _strip_think_only("".join(parts))
        self.calls.append({"task": task, "ms": int((time.monotonic() - t0) * 1000), "chars": len(out)})
        return out

    def json(self, task: str, system: str, user: str, *, schema_name: str, schema: dict,
             max_tokens: int = 500, temperature: float = 0.0) -> dict:
        raw = self.text(task, system, user, max_tokens=max_tokens, temperature=temperature,
                        response_format=json_schema_format(schema_name, schema))
        data = _find_any_json(raw)
        if data is None:
            return {"_parse_error": "no_json", "_raw": raw[:300]}
        return data


def _reasoning_text(delta) -> str:
    """思考の欄（vLLM の reasoning parser が有効なとき）。Qwen3.8-Flash-Next のサーバーは思考をここに返し、本文に </think> を入れない
    （本文の </think> だけで回答の始まりを見ていたため、回答を書いている途中でも 90 秒で打ち切っていた）。"""
    extra = getattr(delta, "model_extra", None) or {}
    return (getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
            or extra.get("reasoning_content") or extra.get("reasoning") or "")


def _answer_started(text: str, thinking: bool = False) -> bool:
    """本文が始まったか。考えさせるとき、思考は開きタグ無しで本文の欄に流れてくる（開きタグはテンプレートの中）ので、
    閉じタグ </think> のあとに文字があれば始まり。"""
    if not text:
        return False
    if thinking:
        return bool(re.search(r"</(think|thinking|redacted_thinking|reasoning)>\s*\S", text, re.I))
    if re.search(r"<(think|thinking|redacted_thinking|reasoning)>", text, re.I):
        return bool(re.search(r"</(think|thinking|redacted_thinking|reasoning)>\s*\S", text, re.I))
    return bool(text.strip())


def _emit_draft(on_delta, text: str) -> None:
    """思考の部分（<think>…</think>）が閉じていない間は送らない。送る側の失敗で生成を止めない。"""
    if re.search(r"<(think|thinking|redacted_thinking|reasoning)>", text, re.I) and not re.search(
            r"</(?:think|thinking|redacted_thinking|reasoning)>", text, re.I):
        return
    try:
        on_delta(_strip_think_only(text))
    except Exception:  # noqa: BLE001
        pass


_THINK_RE = re.compile(r"<(think|thinking|redacted_thinking|reasoning)>.*?</\1>", re.S | re.I)


def _strip_think_only(text: str) -> str:
    # 本文の生成では ``` を残す（コードブロックは使わない指示だが、壊さない）
    text = _THINK_RE.sub("", text or "")
    m = re.search(r"</(?:think|thinking|redacted_thinking|reasoning)>", text, re.I)
    if m:
        text = text[m.end():]
    return text.strip()


def _find_any_json(text: str) -> dict | None:
    data = find_json_object(text)
    if data is not None:
        return data
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None
