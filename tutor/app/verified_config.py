"""誤りの監査（教科書全体の質問 150 問 × 2 組ほか）を行ったときの設定と、いま動いている設定を比べる。

チューターは環境変数で動き方が大きく変わる（答え方の流れ・モデル・説明を書く前に考えさせるか）。監査の結果が当てはまるのは、
監査したときと同じ設定で動いているときだけ。設定を書き忘れても起動はするので、起動時と /health で食い違いを知らせる。
止めはしない（別の設定で動かす理由があるかもしれない。例：開発・比較の測定）。

モデルは管理画面からも切り替えられる（tutor.settings の llm_model。DB に残る）ので、環境変数ではなく、実際に使うモデル名で比べる。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

# 監査したときの設定（研究側の reports/tutor_eval の実行スクリプトと同じ）
VERIFIED_ENV = {
    "TUTOR_FLOW": "qa",                 # 小問に分けて、教科書とコードの計算だけで答える流れ
    "TUTOR_THINK_ANSWER": "all",        # 説明を書く前に考えさせる
    "TUTOR_REASONING_EFFORT": "low",    # その考える量
}
VERIFIED_MODEL = "RedHatAI/Qwen3.8-Flash-Next-NVFP4"
# 何も書かないときの値（コードの既定）。食い違いの説明に使う
_DEFAULT = {"TUTOR_FLOW": "（qa でない流れ）", "TUTOR_THINK_ANSWER": "nonfull", "TUTOR_REASONING_EFFORT": "（指定なし）"}
# 実装と同じ読み方で、監査した値として動くか（キー → 読み方）。読み方がずれると、別の動きなのに「監査したとき」と出たり、
# その逆になったりする（push 前の Codex のレビュー：空白付きの all を監査済みとしていた）
_READ = {
    "TUTOR_FLOW": lambda v: (v or "").strip().lower(),             # core/v2/qa_flow.py
    "TUTOR_THINK_ANSWER": lambda v: "nonfull" if v is None else v,  # core/v2/generate.py（空白も大文字もそのまま）
    "TUTOR_REASONING_EFFORT": lambda v: (v or "").strip(),          # core/v2/llm.py
}
# 書かなければ監査した動きになるが、書くと別の動きになる切り替え（キー → (実装の読み方で読んだ値, 監査した値)）
_SWITCHES = {
    "TUTOR_ENGINE": (lambda v: (v or "v2").strip().lower() != "legacy", "v2"),          # app/v2_adapter.py
    "TUTOR_V2_RETRIEVER": (lambda v: ("units" if v is None else v) == "units", "units"),  # core/v2/retrieval.py
    "TUTOR_RERANK_PREFILTER": (lambda v: _prefilter(v) == 100, "100"),                      # core/v2/units.py prefilter_n
}


def _prefilter(v: str | None) -> int:
    if v is None or not v.strip():
        return 100
    try:
        return max(0, int(v))
    except ValueError:
        return 0


def missing_data(env: Mapping[str, str]) -> list[str]:
    """教科書の本文のデータで、無いもの。本文なので git に入れておらず、git pull だけのサーバーには無い。

    units_v2.json が無いと、説明の質問はすべてエラーになる（計算だけの質問は動くので気づきにくい）。
    """
    path = Path(env.get("TUTOR_UNITS_FILE") or Path(__file__).resolve().parents[1] / "data" / "units" / "units_v2.json")
    return [] if path.exists() else [f"教科書の本文のデータがない：{path}（説明の質問に答えられません）"]


def differences(model: str, env: Mapping[str, str] | None = None) -> list[str]:
    """監査したときの設定と違う点（無ければ空）。"""
    env = os.environ if env is None else env
    out = []
    for key, want in VERIFIED_ENV.items():
        raw = env.get(key)
        if _READ[key](raw) != want:
            # 書いていない → コードの既定。空で書いた → 「（空）」（THINK_ANSWER の空は既定の nonfull ではなく、考えさせない）
            shown = _DEFAULT[key] if raw is None else (raw if raw.strip() else ("（空白）" if raw else "（空）"))
            out.append(f"{key}={shown}（監査したときは {want}）")
    for key, (ok, want) in _SWITCHES.items():
        if not ok(env.get(key)):
            raw = env.get(key)
            out.append(f"{key}={raw if raw and raw.strip() else ('（空白）' if raw else '（空）')}（監査したときは {want}）")
    if (model or "").strip() != VERIFIED_MODEL:
        out.append(f"モデル={model or '（なし）'}（監査したときは {VERIFIED_MODEL}）")
    return out + missing_data(env)


def snapshot(model: str, env: Mapping[str, str] | None = None) -> dict:
    """/health に出す形。aux_figs は参考図を出す設定か（出さなくても、監査した設定の範囲内）。"""
    env = os.environ if env is None else env
    diff = differences(model, env)
    return {"verified": not diff, "differences": diff, "aux_figs": (env.get("TUTOR_AUX_FIGS") or "").strip() == "1"}


def startup_lines(model: str, env: Mapping[str, str] | None = None) -> list[str]:
    diff = differences(model, env)
    if not diff:
        return ["設定：誤りの監査をしたときと同じ設定で動いています。"]
    return ["【注意】誤りの監査をしたときと違う設定で動いています（監査の結果は、この設定には当てはまりません）："] + [f"  - {d}" for d in diff]
