"""説明の回答を 1 文ずつ確かめ、誤りと判定された文だけを直す（直せなければ消す）。

教科書全体の質問の監査（116 問＋修正に使っていない 60 問）で、計算はコードで誤りゼロにできたが、
モデルが書く説明文には重大な誤りが 13〜20% の回答に残り、規則や用語表を足しても新しい種類の誤りが出た。
同じモデル（Qwen）に「この 1 文は数学的に誤りか」を 1 文ずつ聞くと、監査で見つかった重大な誤りの文 41 個のうち 35 個を見つけ、
正しい文 60 個のうち誤りとしたのは 2 個だった（考えさせる判定が時間内に終われば使い、終わらなければ考えさせない判定を使う）。

流れ：文に分ける → 確かめる文を選ぶ → 並列に判定 → 誤りの文だけ、理由を添えて書き直させる → 書き直した文をもう一度判定 →
まだ誤りなら、その文を消す。コードが書いた部分（計算の手順・検算・対比の例・図の文）は確かめない。
既定は止めている（TUTOR_CLAIM_CHECK=1 で動かす）。新しい 60 問では、1 回答あたり 15〜75 秒遅くなるわりに重大な誤りの数は 8 → 8 で減らなかった。
"""
from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait

from . import prompts_v2 as P

SYSTEM = """あなたは大学 1 年の線形代数の採点者です。学生向けの回答の中の「判定する文」1 つだけについて、数学的に誤っているか、
教科書の用語・定義（下の用語表）と食い違っているかを厳しく判定します。言い方が少し雑なだけ、説明が足りないだけなら誤りではありません。
文脈として質問と回答全体を渡しますが、判定するのは指定した文だけです。
数を含む主張（行列の積・行列式・固有値・角度など）は、自分で計算して確かめてください。

""" + P.GLOSSARY
SCHEMA = {"type": "object", "properties": {"wrong": {"type": "boolean"}, "reason": {"type": "string"}},
          "required": ["wrong", "reason"]}

FIX_SYSTEM = """あなたは線形代数のチューターです。回答の中の 1 文が誤りと指摘されました。指摘の理由を読み、その文だけを、
数学的に正しく、教科書の用語・記号（下の用語表）に合った 1 文に書き直してください。前後の文とつながるように、意味の役割は変えません。
確かでないことは書かず、言い切れないなら条件を付けるか、その主張を書かない短い文にします。書き直した 1 文だけを出力します（説明や引用符は付けない）。

""" + P.GLOSSARY

THINK_WAIT_S = float(os.environ.get("TUTOR_CLAIM_THINK_WAIT", "25"))  # 考えさせる判定を待つ時間（過ぎたら考えさせない判定を使う）
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="claim")

# 確かめない部分：コードが書いた行・ブロック
_SKIP_BLOCK = re.compile(r"\*\*(?:比べてみる|この問題の計算|計算の例|教科書の例|教科書の例の原文)\*\*.*?(?=\n\n\*\*|\Z)", re.S)
_SKIP_LINE = re.compile(r"^\s*(?:（検算：|\*\*ここからは|\[\[fig:|<!--|\*\*計算の例\*\*|\$\$)")


def enabled() -> bool:
    return os.environ.get("TUTOR_CLAIM_CHECK", "0") == "1"  # 既定は止める：遅くなる（1 回答 +15〜75 秒）わりに、新しい 60 問で重大な誤りが減らなかった


def sentences(text: str) -> list[str]:
    """確かめる文（本文の文のうち、数学の主張を含みうるもの）。"""
    body = _SKIP_BLOCK.sub("", text or "")
    body = re.sub(r"\$\$.*?\$\$", " ", body, flags=re.S)  # 別行の数式は文から外す（行列の式そのもの）
    out = []
    for line in body.split("\n"):
        if not line.strip() or _SKIP_LINE.match(line):
            continue
        for s in re.split(r"(?<=[。！？])", line):
            s = s.strip()
            if len(s) >= 12 and not s.startswith(("例として", "下の図", "図の")):
                out.append(s)
    return out


def _judge_fast(llm, user: str) -> dict:
    return llm.json("claim_check", SYSTEM, user, schema_name="claim_check", schema=SCHEMA, max_tokens=300)


def _judge_think(llm, user: str) -> dict | None:
    raw = llm.text("claim_check_think", SYSTEM + "\n最後に JSON {\"wrong\": true/false, \"reason\": \"...\"} だけを書く。", user,
                   max_tokens=4000, thinking=True)
    final = raw.split("</think>")[-1]
    m = re.findall(r"\{[^{}]*\"wrong\"\s*:\s*(true|false)[^{}]*\}", final)
    if not m:
        return None
    r = re.search(r"\"reason\"\s*:\s*\"([^\"]*)\"", final)
    return {"wrong": m[-1] == "true", "reason": r.group(1) if r else ""}


def judge_all(llm, question: str, text: str, targets: list[str]) -> list[dict]:
    """各文の判定 [{sentence, wrong, reason, by}]。考えさせる判定と考えさせない判定を同時に始める。"""
    jobs = []
    for s in targets:
        user = f"質問: {question}\n\n回答全体:\n{text}\n\n判定する文:\n{s}"
        jobs.append((s, _POOL.submit(_judge_fast, llm, user), _POOL.submit(_judge_think, llm, user)))
    deadline = time.monotonic() + THINK_WAIT_S
    wait([t for _, _, t in jobs], timeout=max(0.0, deadline - time.monotonic()))
    out = []
    for s, fast, think in jobs:
        res, by = None, "think"
        if think.done() and not think.exception():
            res = think.result()
        if res is None:  # 考えさせる判定が時間内に終わらない・結論が無い
            by = "fast"
            try:
                res = fast.result(timeout=30)
            except Exception:  # noqa: BLE001
                res = {"wrong": False, "reason": "判定できなかった"}
                by = "none"
        if not think.done():
            think.cancel()
        out.append({"sentence": s, "wrong": bool(res.get("wrong")), "reason": str(res.get("reason", ""))[:300], "by": by})
    return out


def _fix(llm, question: str, text: str, sentence: str, reason: str) -> str:
    user = f"質問: {question}\n\n回答全体:\n{text}\n\n誤りと指摘された文:\n{sentence}\n\n指摘の理由:\n{reason}"
    out = llm.text("claim_fix", FIX_SYSTEM, user, max_tokens=400, temperature=0.1).strip()
    out = out.strip("「」\"' \n")
    return out.split("\n")[0].strip()


def check_and_fix(llm, question: str, text: str, on_stage=None) -> tuple[str, dict]:
    """(直した本文, 記録)。誤りの文は書き直し、書き直しても誤りなら消す。"""
    info: dict = {"checked": 0, "flagged": [], "fixed": [], "removed": []}
    targets = sentences(text)
    info["checked"] = len(targets)
    if not targets:
        return text, info
    t0 = time.monotonic()
    first = judge_all(llm, question, text, targets)
    info["judge_ms"] = int((time.monotonic() - t0) * 1000)
    info["by"] = {k: sum(1 for j in first if j["by"] == k) for k in ("think", "fast", "none")}
    bad = [j for j in first if j["wrong"]]
    info["flagged"] = [{"sentence": j["sentence"][:200], "reason": j["reason"][:200]} for j in bad]
    if not bad:
        return text, info
    if on_stage:
        on_stage()
    fixes = list(_POOL.map(lambda j: (j, _fix(llm, question, text, j["sentence"], j["reason"])), bad))
    new_text = text
    for j, new in fixes:
        if new and new != j["sentence"]:
            new_text = new_text.replace(j["sentence"], new, 1)
    second = judge_all(llm, question, new_text, [new for _, new in fixes if new])
    still = {r["sentence"] for r in second if r["wrong"]}
    for j, new in fixes:
        if not new or new in still:
            # 直しても誤り：その文を消す（元の文も直した文も残さない）
            new_text = new_text.replace(new or j["sentence"], "", 1)
            info["removed"].append({"sentence": j["sentence"][:200], "reason": j["reason"][:200]})
        else:
            info["fixed"].append({"before": j["sentence"][:200], "after": new[:200]})
    new_text = re.sub(r"[ \t]+\n", "\n", new_text)
    new_text = re.sub(r"\n{3,}", "\n\n", new_text).strip()
    info["total_ms"] = int((time.monotonic() - t0) * 1000)
    return new_text, info
