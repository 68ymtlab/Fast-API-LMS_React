"""M5 抽出：学生の問題文を ExtractedProblem（JSON）に書き出す（設計書 5.2・5.5）。

1. まず parse_text.try_parse（LLM なし）。形がはっきりしていれば、それで終わり（読み間違いが0・速い）。
2. 読めなければ LLM に書き写させる。`votes` 回呼び、候補を全部返す（多数決・照合は extract_check.py）。

LLM の呼び方は tutor_session._chat_json と同じ：ゲートウェイがストリームを強制するので stream=True、
thinking なし（LLM_EXTRA_BODY）、response_format（json_schema）で出力を拘束する。
LLM に繋がらない・応答しないときは、握りつぶさずに質問を打ち切る（llm_errors.abort_if_llm_down → LLMDownAbort）。
それ以外の失敗（JSON が壊れている・スキーマに合わない）は errors に記録して続ける。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from llm_errors import abort_if_llm_down

from .parse_text import normalize_entry, try_parse
from .prompts import EXTRACTION_RESPONSE_FORMAT, build_messages
from .schema import ExtractedProblem

# 多数決用に複数回呼ぶときの温度（温度 0 だと毎回同じ答えになり、多数決の意味がない）
VOTE_TEMPERATURE = 0.7


class VoteError(BaseModel):
    vote: int                 # 何回目の呼び出しか（0 始まり）
    kind: str                 # "no_json" / "json_fail" / "schema" / "llm_error"
    detail: str = ""


class ExtractionResult(BaseModel):
    candidates: list[ExtractedProblem] = Field(default_factory=list)
    raw_outputs: list[str] = Field(default_factory=list)     # LLM の生の出力（呼び出しごと）
    errors: list[VoteError] = Field(default_factory=list)    # 候補にならなかった呼び出し
    used_llm: bool = False
    latency_ms: int = 0
    model: str | None = None
    votes: int = 0            # LLM を呼んだ回数
    temperature: float | None = None


# ---------------------------------------------------------------------------
# LLM の出力から JSON を取り出す
# ---------------------------------------------------------------------------

_THINK_CLOSE_RE = re.compile(r"</(?:think|thinking|redacted_thinking|reasoning)>", re.I)
_THINK_OPEN_RE = re.compile(r"<(?:think|thinking|redacted_thinking|reasoning)>", re.I)
_FENCE_RE = re.compile(r"```(?:json)?", re.I)


def strip_thinking(text: str) -> str:
    """思考の部分を落とす。

    deeprag_search._strip_thinking_process は <thinking>/<redacted_thinking> しか扱わず、前置きが長いと
    「最初の」JSON らしい塊を返す（思考の中の下書きを拾う）。ここでは Qwen の <think> も落とし、
    JSON は find_json_object が「最後の」完全なものを選ぶ。
    """
    closes = list(_THINK_CLOSE_RE.finditer(text))
    if closes:
        text = text[closes[-1].end():]
    m = _THINK_OPEN_RE.search(text)
    if m:   # 閉じていない思考（max_tokens で切れた）。その後ろに JSON は無い
        text = text[:m.start()]
    return _FENCE_RE.sub("", text).strip()


def _fix_backslashes(blob: str) -> str:
    # LaTeX の「\begin」などを JSON の不正なエスケープとして書いてしまうことがある（_chat_json と同じ直し方）
    # エスケープは左から1組ずつ読むので、正しく書かれた「\\」（LaTeX の行区切り）は壊さない
    return re.sub(
        r'\\(u[0-9a-fA-F]{4}|.)',
        lambda m: m.group(0) if m.group(1)[0] in '\\"/bfnrt' or len(m.group(1)) == 5 else "\\\\" + m.group(1),
        blob,
        flags=re.S,
    )


def find_json_object(text: str) -> dict[str, Any] | None:
    """文の中から JSON オブジェクトを探す。"operation" を持つものを優先し、複数あれば最後のもの（下書きの後の清書）。"""
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    i = text.find("{")
    while i >= 0:
        nxt = i + 1
        try:
            obj, end = decoder.raw_decode(text, i)
            nxt = end
        except json.JSONDecodeError:
            try:   # 直した文では位置がずれるので、次は i+1 から探す（中の小さな {} は operation を持たない）
                obj, _ = decoder.raw_decode(_fix_backslashes(text[i:]))
            except json.JSONDecodeError:
                obj = None
        if isinstance(obj, dict):
            found.append(obj)
        i = text.find("{", nxt)
    if not found:
        return None
    with_op = [o for o in found if "operation" in o]
    if with_op:
        return with_op[-1]
    # 壊れたエスケープを直して外側が読めたときも、中の { } を続けて読む（位置がずれるため）。中の要素だけを返すと
    # 外側の答え（{"answers": [...]}）が消え、qa の小問がすべて「書かれていない」になった（2026-12-12、\overrightarrow）
    top = [o for o in found if not any(c is not o and _contains(c, o) for c in found)]
    return (top or found)[-1]


def _contains(container: Any, obj: dict) -> bool:
    """container の中（入れ子を含む）に obj と同じ dict があるか。"""
    vals = container.values() if isinstance(container, dict) else container if isinstance(container, list) else ()
    return any(v == obj or _contains(v, obj) for v in vals if isinstance(v, (dict, list)))


def _as_entry(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return normalize_entry(repr(v) if isinstance(v, float) else str(v))
    if isinstance(v, str):
        return normalize_entry(v)
    return v


def _coerce(data: dict[str, Any]) -> dict[str, Any]:
    """スキーマに通す前の、値を変えない整え（数→文字列、null の名前を落とす、マイナスの異体を「-」に）。"""
    out = dict(data)
    for key in ("matrices", "vectors", "params"):
        d = out.get(key)
        if d is None:
            out[key] = {}
            continue
        if not isinstance(d, dict):
            continue
        clean: dict[str, Any] = {}
        for name, val in d.items():
            if val is None or val == [] or val == "":
                continue
            if key == "matrices" and isinstance(val, list):
                clean[name] = [[_as_entry(e) for e in row] if isinstance(row, list) else row for row in val]
            elif key == "vectors" and isinstance(val, list):
                clean[name] = [_as_entry(e) for e in val]
            elif key == "params":
                clean[name] = _as_entry(val) if not isinstance(val, str) else val.strip()
            else:
                clean[name] = val
        out[key] = clean
    if out.get("method_hint") in ("", "null", "none", "None"):
        out["method_hint"] = None
    span = out.get("source_text_span")
    if span is None:
        out["source_text_span"] = ""
    elif isinstance(span, str):
        # 「\begin」「\frac」を JSON のエスケープ（\b・\f）として読んでしまった分を戻す
        out["source_text_span"] = span.replace("\b", "\\b").replace("\f", "\\f")
    return out


def parse_llm_output(text: str) -> tuple[ExtractedProblem | None, VoteError | None]:
    """LLM の出力1つを ExtractedProblem にする。失敗は例外にせず (None, VoteError) で返す。"""
    body = strip_thinking(text or "")
    data = find_json_object(body)
    if data is None:
        kind = "json_fail" if "{" in body else "no_json"
        return None, VoteError(vote=-1, kind=kind, detail=body[:200])
    try:
        return ExtractedProblem.model_validate(_coerce(data)), None
    except ValidationError as exc:
        return None, VoteError(vote=-1, kind="schema", detail=str(exc)[:400])


# ---------------------------------------------------------------------------
# LLM を呼ぶ
# ---------------------------------------------------------------------------


def _default_client():
    from deeprag_search import llm_client

    return llm_client


def _default_model() -> str:
    from deeprag_search import LLM_MODEL

    return LLM_MODEL


def _extra_body() -> dict[str, Any]:
    from deeprag_search import LLM_EXTRA_BODY   # thinking なし（Qwen3 の chat_template_kwargs）

    extra = dict(LLM_EXTRA_BODY)
    extra["response_format"] = EXTRACTION_RESPONSE_FORMAT
    return extra


def _stream_text(client, *, model: str, text: str, temperature: float, max_tokens: int) -> str:
    stream = client.chat.completions.create(
        model=model,
        messages=build_messages(text),
        temperature=temperature,
        max_tokens=max_tokens,
        stream=True,
        extra_body=_extra_body(),
    )
    parts: list[str] = []
    for chunk in stream:
        if not getattr(chunk, "choices", None):
            continue
        delta = chunk.choices[0].delta
        if delta is not None and getattr(delta, "content", None):
            parts.append(delta.content)
    return "".join(parts)


def extract_problem(
    text: str,
    *,
    client=None,
    model: str | None = None,
    votes: int = 1,
    temperature: float = 0.0,
    max_tokens: int = 400,
    use_parser: bool = True,
) -> ExtractionResult:
    """学生の文から問題を書き出す。候補は votes 個まで（失敗した回は errors に入る）。

    - use_parser=True なら、まず LLM なしで読む。読めたら候補1つ・used_llm=False で返す。
    - votes=1 は温度 temperature（既定 0）。votes>1 は、温度が 0 なら VOTE_TEMPERATURE を使う（回ごとに違いが出るように）。
    - LLM に繋がらない・応答しないときは LLMDownAbort が上がる（質問を打ち切る。app/main.py の llm_guard が受ける）。
    """
    t0 = time.monotonic()
    if use_parser:
        parsed = try_parse(text)
        if parsed is not None:
            return ExtractionResult(candidates=[parsed], used_llm=False,
                                    latency_ms=int((time.monotonic() - t0) * 1000))

    votes = max(1, int(votes))
    temp = temperature if votes == 1 or temperature > 0 else VOTE_TEMPERATURE
    client = client if client is not None else _default_client()
    model = model or _default_model()
    result = ExtractionResult(used_llm=True, model=model, votes=votes, temperature=temp)
    for i in range(votes):
        try:
            raw = _stream_text(client, model=model, text=text, temperature=temp, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001
            abort_if_llm_down(exc)   # 繋がらない・サーバーの不調なら、ここで質問ごと打ち切る
            result.raw_outputs.append("")
            result.errors.append(VoteError(vote=i, kind="llm_error", detail=f"{type(exc).__name__}: {str(exc)[:200]}"))
            continue
        result.raw_outputs.append(raw)
        problem, err = parse_llm_output(raw)
        if problem is not None:
            result.candidates.append(problem)
        else:
            assert err is not None
            err.vote = i
            result.errors.append(err)
    result.latency_ms = int((time.monotonic() - t0) * 1000)
    return result
