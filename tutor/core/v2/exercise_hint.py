"""演習の問題は答えを出さずにヒントにとどめる。

実験（演習 → 自動採点 → 解き直し）では、演習の問題をそのままチューターに入れると最後の答えまで出てしまい、
自動採点が学生の力を測らなくなる。そこで、登録した演習の行列と同じ行列の計算を頼まれたときは、
  - 解き方の方針と最初の 1 段だけを出す
  - 「次のヒント」で 1 段ずつ増やす（最後の段＝答えの出る段は出さない）
  - 学生が入れた答えの正誤だけを確かめる（正解は見せない）
とする。

演習の登録：環境変数 TUTOR_EXERCISES_FILE、なければ tutor/config/exercises.json。ファイルが無ければこの機能は働かない。
形式は tutor/config/exercises.example.json を参照。
  {"exercises": [{"id": "E1", "label": "演習1", "matrices": {"A": [["1","2"],["3","4"]]}, "vectors": {"b": ["1","2"]}}]}
行列の値が同じなら、頼まれた操作（行列式・固有値など）によらず演習とみなす（同じ行列で別の量を聞いて答えを得るのを防ぐ）。
"""
from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path

from calc.schema import ExtractedProblem

_DEFAULT_FILE = Path(__file__).resolve().parents[2] / "config" / "exercises.json"
_cache: dict = {"path": None, "mtime": None, "items": []}


def _norm(v) -> str:
    s = str(v).strip().replace("−", "-").replace(" ", "")
    try:
        return str(Fraction(s))
    except (ValueError, ZeroDivisionError):
        return s


def _key(rows) -> tuple | None:
    if not isinstance(rows, list) or not rows:
        return None
    if all(isinstance(r, list) for r in rows):
        return tuple(tuple(_norm(x) for x in r) for r in rows)
    return (tuple(_norm(x) for x in rows),)  # ベクトル


def load() -> list[dict]:
    """登録された演習（ファイルが変わったら読み直す）。"""
    path = Path(os.environ.get("TUTOR_EXERCISES_FILE") or _DEFAULT_FILE)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        _cache.update(path=str(path), mtime=None, items=[])
        return []
    if _cache["path"] == str(path) and _cache["mtime"] == mtime:
        return _cache["items"]
    data = json.loads(path.read_text(encoding="utf-8"))
    items = []
    for ex in data.get("exercises", []):
        keys = set()
        mats = ex.get("matrices") or {}
        vecs = ex.get("vectors") or {}
        for m in mats.values():
            k = _key(m)
            if k:
                keys.add(k)
        # 連立方程式は A と b を並べた拡大係数行列でも一致させる
        A, b = mats.get("A"), vecs.get("b")
        if A and b and len(A) == len(b):
            keys.add(_key([list(r) + [x] for r, x in zip(A, b)]))
        items.append({"id": ex.get("id", ""), "label": ex.get("label") or ex.get("id") or "演習", "keys": keys})
    _cache.update(path=str(path), mtime=mtime, items=items)
    return items


def match(p: ExtractedProblem) -> dict | None:
    """問題の行列が演習の行列と同じなら、その演習。"""
    exercises = load()
    if not exercises:
        return None
    keys = {_key(m) for m in (p.matrices or {}).values()}
    A, b = (p.matrices or {}).get("A"), (p.vectors or {}).get("b")
    if A and b and len(A) == len(b):
        keys.add(_key([list(r) + [x] for r, x in zip(A, b)]))
    keys.discard(None)
    for ex in exercises:
        if keys & ex["keys"]:
            return ex
    return None


def max_steps(n_steps: int) -> int:
    """見せてよい段の数（最後の段＝答えの出る段は見せない）。"""
    return max(0, n_steps - 1)
