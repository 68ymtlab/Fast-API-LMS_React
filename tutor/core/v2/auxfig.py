"""補足の図：節ごとにあらかじめ作って点検した、動かせる図（data/auxfigs）。回答の下に「図で見る」の 1 行として出す（既定は使わない）。

なぜ（agents/workspace/reports/tutor_eval/figanchor/README.md、2026-12-15）：
- 図の誤りは描き方ではなく選び方で起きる（テンプレートの図の選び違いが、確かめた部分の重大な誤りになった）。
- 節単位で出すと、教科書を引いた回答のほぼ全部に図が付き、60 件中 16 件が質問と合わなかった。
- 図ごとに「直接図解している教科書の塊」を決めた対応表（anchors.json）だけでも、96 件中 5 件が合わなかった
  （1 つの定理の塊に複数の性質が並ぶ、質問の対象が別、質問の勘違いを強める）。
- 対応表に加えて、モデルに「質問の中心と図が合うか」を yes/no で答えさせ、両方が通ったときだけ出すと、
  指示文を決めていない側の回答で 27 件中 合う 22・薄い 5・合わない 0。

決まり：
- 図を選ぶのはコード（回答が実際に使った教科書の塊 → 対応表）。モデルは止めることしかできない（yes 以外・読めない・失敗は出さない）。
- 1 回答に 1 枚まで。回答の本文には入れない（確かめた部分にも入れない）。画面は閉じた 1 行で出し、学生が開く。
- 判定の呼び出しは、説明を書く呼び出しと並行に走らせる（待ち時間を増やさない）。
- 出すのは、数値の自動検査（tests_auxfigs/run.py）に通った図だけ。検査に通った図と HTML の sha256 を checked.json に記録し、
  中身が一致する図だけを使う（図を書きかえたら、検査を走らせ直すまで出ない。教員が全部の図を確認する代わりの守り）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from functools import lru_cache
from pathlib import Path

FIG_ID = re.compile(r"^S\d{2}-\d$")

GATE_SYSTEM = """あなたは線形代数の授業の助手です。学生の質問と、あらかじめ用意された図の説明を読み、その図を質問の答えの下に「補足の図」として出してよいかを判定します。JSON だけを書きます。
図は教科書の例の数値で描いてあり、学生の問題の数値とは違います（そのことは図に注記されます）。数値や行列が違うことだけを理由に no にしません。
- fit = "yes"：図が見せる考え方・性質・しくみが、質問の中心と同じ。数値が違っても、図を見れば質問の中心が目で分かる。
- fit = "no"：質問の中心が、図が見せるものと別のとき。たとえば、同じ単元の別の性質、別の対象（平面と空間、ベクトルと行列、2次と3次で話が変わるもの）、特別な場合や例外（0 になる・解が無い・重なる・対角化できない など図に無い場合）、計算の手順そのもの、記号や用語の読み方。図が質問の勘違いを強めうるときも no。迷ったら no。
出力：{"asks": "質問の中心を一言で", "shows": "図が見せる考え方を一言で", "fit": "yes" または "no"}"""
GATE_SCHEMA = {"type": "object",
               "properties": {"asks": {"type": "string"}, "shows": {"type": "string"}, "fit": {"type": "string", "enum": ["yes", "no"]}},
               "required": ["asks", "shows", "fit"], "additionalProperties": False}


def enabled() -> bool:
    return os.environ.get("TUTOR_AUX_FIGS", "").strip() == "1"


def data_dir() -> Path:
    return Path(os.environ.get("TUTOR_AUX_FIGS_DIR") or (Path(__file__).resolve().parents[2] / "data" / "auxfigs"))


@lru_cache(maxsize=4)
def _load(root: str) -> tuple[dict, dict]:
    """(図の一覧, 塊 → 図)。対応表が無い・読めない図、HTML が無い図、数値の検査の記録と中身が一致しない図は使わない。"""
    p = Path(root) / "anchors.json"
    try:
        figs = json.loads(p.read_text(encoding="utf-8")).get("figures") or {}
    except (OSError, ValueError):
        return {}, {}
    try:
        checked = json.loads((Path(root) / "checked.json").read_text(encoding="utf-8")).get("figures") or {}
    except (OSError, ValueError):
        checked = {}

    def ok(fid: str) -> bool:
        f = Path(root) / "html" / f"{fid}.html"
        want = (checked.get(fid) or {}).get("sha256")
        return bool(FIG_ID.match(fid) and want and f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == want)

    figs = {fid: f for fid, f in figs.items() if ok(fid)}
    by_uid: dict[str, str] = {}
    for fid, f in figs.items():
        for uid in f.get("uids") or []:
            by_uid.setdefault(uid, fid)
    return figs, by_uid


def reload() -> None:
    _load.cache_clear()


def pick(used_uids: list[str], *, hidden: set | frozenset = frozenset(), shown: list | tuple = ()) -> dict | None:
    """回答が使った塊を上から見て、最初に対応のある図（1 枚）。学生が隠した図・この会話でもう出した図は選ばない。"""
    figs, by_uid = _load(str(data_dir()))
    for uid in used_uids:
        fid = by_uid.get(uid)
        if fid and fid not in hidden and fid not in shown:
            return {"id": fid, "uid": uid, **figs[fid]}
    return None


def gate_user(question: str, fig: dict) -> str:
    return f"質問：{question}\n\n図の題：{fig.get('title', '')}\n図が描くもの：{fig.get('draws', '')}\n図で見るポイント：{fig.get('look', '')}"


def gate(llm, question: str, fig: dict) -> tuple[bool, dict]:
    """モデルの判定。yes とはっきり答えたときだけ True（読めない出力・エラーの入った出力は False）。"""
    out = llm.json("fig_gate", GATE_SYSTEM, gate_user(question, fig), schema_name="fig_gate", schema=GATE_SCHEMA)
    out = out if isinstance(out, dict) else {}
    return out.get("fit") == "yes", {k: out.get(k) for k in ("asks", "shows", "fit") if out.get(k) is not None}


def public(fig: dict) -> dict:
    """画面に渡す形（対応表の塊や判定用の説明は渡さない）。"""
    return {"id": fig["id"], "kind": "aux", "title": fig.get("title", ""), "look": fig.get("look", ""),
            "caution": fig.get("caution", "")}


def html_path(fig_id: str) -> Path | None:
    """図の HTML。id の形が違う・対応表に無い・ファイルが無いときは None。"""
    if not FIG_ID.match(fig_id or ""):
        return None
    figs, _ = _load(str(data_dir()))
    p = data_dir() / "html" / f"{fig_id}.html"
    return p if fig_id in figs and p.is_file() else None
