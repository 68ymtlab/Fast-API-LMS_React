"""教科書の根拠単位（338塊、ベンチ v2 の units_v2_fixed.json）で検索する。

なぜ:
  本番の RAG は LLM が抜き出したエンティティ（672件、要約1行＋数式）を検索しており、教科書の位置を持たず、
  見出しの崩れも引き継いでいた。338塊は教科書本文を定義・定理・証明・例題・解答・例・注・説明で区切ったもので、
  見出しの階層は直してあり、例題と解答の組も分かる。
  ベンチ v2（dev 576問、答えられる@5）では、塊を ruri-v3-reranker-310m で全件並べ替えて例題と解答を組にする
  方式（rr_all_pair）が 0.917、bge-m3 上位50件だけを並べ替える方式（winner_v1）が 0.877 だった。

データ:
  tutor/data/units/units_v2.json（研究側 rag/decisionrag/bench_v2/units_v2_fixed.json の写し）。
  教科書の本文そのものなので git には入れない（tutor/data/units/.gitignore）。sync_from_agents.sh が写す。
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

_DATA: dict | None = None
_LOCK = threading.Lock()

LABEL_RE = re.compile(r"(?m)^[ \u3000]*(?:\*\*)?(例題|定理|定義|系|問)[ \u3000]*([0-9０-９]+)[.．]([0-9０-９]+)")
Z2H = str.maketrans("０１２３４５６７８９．", "0123456789.")


def units_path() -> Path:
    p = os.environ.get("TUTOR_UNITS_FILE")
    if p:
        return Path(p)
    return Path(__file__).resolve().parents[2] / "data" / "units" / "units_v2.json"


def available() -> bool:
    return _DATA is not None or units_path().exists()


def _strip_en(t: str) -> str:
    """「行列式の計算法（calculation method of determinants）」→「行列式の計算法」"""
    t = (t or "").strip()
    return re.sub(r"[（(][^（）()]*[A-Za-z][^（）()]*[）)]\s*$", "", t).strip()


def _sec(section: str) -> tuple[str | None, str]:
    """「3.1　行列式の定義とその計算（2次・3次）」→ ("3.1", "行列式の定義とその計算（2次・3次）")"""
    s = (section or "").strip()
    m = re.match(r"^([0-9０-９]+[.．][0-9０-９]+)[\s　]*(.*)$", s)
    if m:
        return m.group(1).translate(Z2H), _strip_en(m.group(2).replace("（発展）", "").strip())
    m = re.match(r"^([A-C](?:\.[0-9])?)[\s　]+(.*)$", s)  # 付録 A / B.1 / C
    if m:
        return f"付録{m.group(1)}", _strip_en(m.group(2))
    return None, _strip_en(s)


def _label(text: str) -> str | None:
    m = LABEL_RE.search((text or "")[:400])  # 行頭の「例題4.2」など（前置きの文の後に来ることがある）
    if not m:
        return None
    return f"{m.group(1)}{int(m.group(2).translate(Z2H))}.{int(m.group(3).translate(Z2H))}"


def figures_path() -> Path:
    return units_path().with_name("figures.json")


def _load_figures() -> list[dict]:
    try:
        return json.loads(figures_path().read_text(encoding="utf-8")).get("figures") or []
    except (OSError, ValueError):
        return []


def _build(units: list[dict], figures: list[dict] | None = None) -> dict:
    order = [u["uid"] for u in units]
    by = {u["uid"]: u for u in units}
    # 例題の直後の解答・証明を組にする（ベンチ v2 の 31_pair_baselines.py と同じ決め方）
    partner = {a: b for a, b in zip(order, order[1:])
               if by[a]["kind"] == "例題" and by[b]["kind"] in ("解答", "証明")}
    parent = {b: a for a, b in partner.items()}
    loc = {}
    for u in units:
        sec_no, sec_title = _sec(u.get("section", ""))
        lab = _label(u.get("text", ""))
        if not lab and u["uid"] in parent:  # 解答は例題の番号で呼ぶ
            lab = _label(by[parent[u["uid"]]].get("text", ""))
        loc[u["uid"]] = {"sec_no": sec_no, "sec_title": sec_title, "sub": _strip_en(u.get("subsection", "")),
                         "label": lab, "kind": u.get("kind", ""), "chapter": u.get("chapter", "")}
    figs_by_uid: dict[str, list[dict]] = {}
    fig_by_id: dict[str, dict] = {}
    for f in figures or []:
        figs_by_uid.setdefault(f["uid"], []).append(f)
        fig_by_id[f["id"]] = f
    return {"units": units, "order": order, "by": by, "partner": partner, "parent": parent, "loc": loc,
            "figs_by_uid": figs_by_uid, "fig_by_id": fig_by_id}


def data() -> dict:
    global _DATA
    with _LOCK:
        if _DATA is None:
            raw = json.loads(units_path().read_text(encoding="utf-8"))
            _DATA = _build(raw["units"] if isinstance(raw, dict) else raw, _load_figures())
        return _DATA


def set_data(units: list[dict] | None, figures: list[dict] | None = None) -> None:
    """テスト用：塊（と図）を差しかえる（None で次に使うとき読み直す）。"""
    global _DATA
    with _LOCK:
        _DATA = _build(units, figures) if units is not None else None


def examples_for(uid: str) -> list[str]:
    """説明・定理・定義の塊のあとに、同じ小見出しで最初に出てくる例題と、その解答（教科書の例をそのまま使うため）。"""
    d = data()
    if uid not in d["by"] or d["by"][uid].get("kind") not in ("説明", "定理", "定義", "注"):
        return []
    sub = d["by"][uid].get("subsection", "")
    sec = d["by"][uid].get("section", "")
    i = d["order"].index(uid)
    for u in d["order"][i + 1:]:
        x = d["by"][u]
        if x.get("subsection", "") != sub or x.get("section", "") != sec:
            break
        if x.get("kind") == "例題":
            return [u] + ([d["partner"][u]] if u in d["partner"] else [])
    return []


_REF_RE = re.compile(r"(例題|定理|定義|系|問)[ \u3000]*([0-9０-９]+)[.．]([0-9０-９]+)")


def refs_in(text: str) -> list[dict]:
    """本文に出てくる「例題 2.4」「定理3.6」などを、教科書の塊（uid）に結びつける（画面で開けるように）。
    学生には教科書の抜粋が見えないので、参照された例題を出典欄から開けるようにする（比較 8 回目）。"""
    if not text or not available():
        return []
    d = data()
    by_label: dict[str, str] = {}
    for uid in d["order"]:
        lab = d["loc"][uid].get("label")
        if lab and lab not in by_label and d["by"][uid].get("kind") != "解答":
            by_label[lab] = uid
    out, seen = [], set()
    for m in _REF_RE.finditer(text):
        lab = f"{m.group(1)}{int(m.group(2).translate(Z2H))}.{int(m.group(3).translate(Z2H))}"
        if lab in seen or lab not in by_label:
            continue
        seen.add(lab)
        out.append({"label": lab, "uid": by_label[lab]})
    return out[:4]


_TEXT_CACHE: dict = {}


def term_in_textbook(term: str) -> bool | None:
    """用語が教科書の本文に一度でも出てくるか（NFKC で比べる）。塊が無ければ None（判断しない）。"""
    import unicodedata

    t = unicodedata.normalize("NFKC", (term or "").strip())
    t = re.sub(r"[（(].*?[）)]|って.*$|とは.*$|の(意味|定義|求め方|計算).*$", "", t).strip()
    if len(t) < 2 or not available():
        return None
    d = data()
    key = id(d)
    if _TEXT_CACHE.get("key") != key:
        _TEXT_CACHE.update(key=key, text=unicodedata.normalize("NFKC", "\n".join(
            u.get("text", "") + u.get("subsection", "") + u.get("section", "") for u in d["units"])))
    return t in _TEXT_CACHE["text"]


def pairup(ranking: list[str]) -> list[str]:
    """例題の直後にその解答を置く（解答が先に来たら例題を前に置く）。"""
    d = data()
    out, seen = [], set()
    for u in ranking:
        if u in seen:
            continue
        a = d["parent"].get(u, u)
        grp = [a, d["partner"][a]] if a in d["partner"] else [u]
        for x in grp:
            if x not in seen:
                out.append(x)
                seen.add(x)
    return out


def result(uid: str, score: float | None = None) -> dict:
    """検索結果1件（DeepRAGSearcher の結果と同じ鍵も持たせる）。"""
    d = data()
    u, loc = d["by"][uid], d["loc"][uid]
    return {"entity_id": uid, "uid": uid, "type": u.get("kind", ""), "content": u.get("text", ""), "latex": "",
            "section": loc["sub"] or loc["sec_title"], "sec_no": loc["sec_no"], "sec_title": loc["sec_title"],
            "sub": loc["sub"], "label": loc["label"], "rerank_score": score if score is not None else 0.0,
            "source": "units_v2", "figures": list(d["figs_by_uid"].get(uid, []))}


def passage(uid: str) -> dict:
    """出典の本文。例題なら解答も、解答なら例題も並べる。"""
    d = data()
    if uid not in d["by"]:
        raise KeyError(uid)
    a = d["parent"].get(uid, uid)
    group = [a, d["partner"][a]] if a in d["partner"] else [uid]
    loc = d["loc"][uid]
    parts = []
    focus = 0
    for i, x in enumerate(group):
        if x == uid:
            focus = i
        k = d["by"][x].get("kind", "")
        txt = d["by"][x].get("text", "")
        parts.append({"uid": x, "kind": k, "md": txt,
                      "figures": [{"id": f["id"], "path": f["path"], "caption": f["caption"]}
                                  for f in d["figs_by_uid"].get(x, [])]})
    head = [loc["sec_no"] or "", loc["sub"] or loc["sec_title"], loc["label"] or ""]
    return {"title": " ".join(h for h in head if h).strip(), "parts": parts, "focus": focus,
            "chapter": loc["chapter"], "section": loc["sec_title"]}


# ---------------------------------------------------------------------------
# 検索
# ---------------------------------------------------------------------------

PREFILTER_DEFAULT = 100


def prefilter_n() -> int:
    """並べ替えの前に bge-m3 で残す塊の数（TUTOR_RERANK_PREFILTER。未指定なら 100、0 なら絞らず全塊を並べ替える）。"""
    raw = os.environ.get("TUTOR_RERANK_PREFILTER")
    if raw is None or not raw.strip():
        return PREFILTER_DEFAULT
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


class UnitSearcher:
    """塊を ruri-v3-reranker-310m で並べ替え、例題と解答を組にして上位を返す（ベンチ v2 の rr_all_pair）。

    先に bge-m3 の埋め込みで検索語ごとに N 塊（TUTOR_RERANK_PREFILTER、既定 100。0 で全塊）へ絞ってから並べ替える（2 段構え）。
    なぜ: 全塊の並べ替えは塊の数に比例して重く（338 塊で 1 回 中央値 0.86 秒、生成と同じ GPU を取り合うと 5 秒台）、
    教科書を増やすとそのまま伸びる。絞れば並べ替えは N 塊で止まる。
    ベンチ v2（質問そのままの 1 回の検索、答えられる@5）では、全塊 dev 0.917 / test 0.891 に対し、
    bge-m3 上位 100 → ruri で dev 0.911 / test 0.889（対応のある比較で差なし、p=0.25 / 1）、上位 50 では dev で有意に落ちた
    （rag/decisionrag/results/bench_v2_prefilter.md）。BM25 を足しても上がらなかったので 1 段目は bge-m3 だけ。
    チューターの最初の検索（検索語 2 つ・定義を添える）でも、N=100 で dev 576 問の答えられる@5 は 0.924 → 0.922（負け 1 問）、
    修正に使っていない 120 問の出典の当たりは 113 → 113、1 回の時間は 0.81 → 0.35 秒（同時 3 人で 1.71 → 0.60 秒）。
    塊の埋め込みは見出し付きの文（_doc_text）で作る。本文だけだと dev で負けが 7 問に増えた（reports/tutor_eval/prefilter）。
    150 問の確かめ（Opus の監査）でも、誤りなし／軽微のみ／不足／重大あり が 89／43／15／3（全塊の前回 88／44／14／4）で、
    検索の結果が変わった 46 問の悪化・改善は 10／9（変わらない 104 問は 17／16）と、揺れの範囲だった
    （reports/tutor_eval/recheck_pf100）。それで既定にした。
    埋め込みに失敗したら全塊の並べ替えに戻す（答えを止めない）。"""

    def __init__(self, rerank=None, embed=None):
        self._rerank = rerank or _vllm_rerank
        self._embed = embed or _vllm_embed
        # 検索のたびの検索語の埋め込みは短い時間で諦める（埋め込みの API が詰まっても、答えを長く待たせない）
        self._embed_q = embed or (lambda texts: _vllm_embed(texts, timeout=QUERY_EMBED_TIMEOUT_SEC))
        data()

    def warm(self) -> None:
        """起動時に塊の埋め込みを用意する（保存が無い・読めないときは作る。/app/data は読むだけなので起動ごとに作る）。
        失敗しても何もしない（最初の検索でもう一度試し、だめなら全塊に戻る）。"""
        if not prefilter_n():
            return
        try:
            unit_vectors(data(), self._embed, wait=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  [units] 塊の埋め込みを用意できませんでした（検索は全塊の並べ替えに戻ります）: {type(exc).__name__}: {exc}"[:300], flush=True)

    def _candidates(self, d: dict, queries: list[str], n: int) -> tuple[list[list[int]], list[list[float]]]:
        """検索語ごとに、bge-m3 の近さで上位 n 塊の位置（d["order"] の添字）と、全塊との近さを返す。
        候補には、例題と解答の組の相方も入れる（組にしたとき、並べ替えていない相方が点 0 のまま先頭に来て、
        点で決める判断（分野外の救済など）を外していた：push 前の Codex のレビュー）。
        塊の埋め込みが用意できていない（作っている途中・少し前に失敗した）ときは待たずに例外にする（呼び出し側で全塊に戻る）。"""
        import numpy as np

        _embed_ok()
        uv = unit_vectors(d, self._embed, wait=False)
        try:
            qv = np.asarray(self._embed_q(queries), dtype=np.float32)
        except Exception:
            _embed_failed()
            raise
        if qv.ndim != 2 or qv.shape[0] != len(queries) or qv.shape[1] != uv.shape[1]:
            raise RuntimeError(f"query embeddings shape {qv.shape}")
        qv /= np.maximum(np.linalg.norm(qv, axis=1, keepdims=True), 1e-9)
        sims = qv @ uv.T
        pos = {u: i for i, u in enumerate(d["order"])}
        mates = {pos[a]: pos[b] for a, b in d["partner"].items()}
        mates.update({b: a for a, b in mates.items()})
        cands = []
        for s in sims:
            top = {int(i) for i in np.argsort(-s, kind="stable")[:n]}
            cands.append(sorted(top | {mates[i] for i in top if i in mates}))
        return cands, [[float(x) for x in s] for s in sims]

    def search(self, query: str, top_k: int = 5, generate_answer: bool = False,
               allow_fail_decompose: bool = False, extra_queries: list[str] | None = None, **_kw) -> dict:
        """extra_queries があれば、それぞれで並べ替えて塊ごとに高いほうの点を使う（質問そのままと、モデルが作った検索語は
        別の質問で外れるので、両方を使うと当たりが増えた：修正に使っていない 60 問で 46 → 54）。"""
        d = data()
        order = d["order"]
        docs = [_doc_text(d, u) for u in order]
        queries = [q for q in dict.fromkeys([strip_numbers(query), *(strip_numbers(q) for q in (extra_queries or []))]) if q]
        queries = queries or [query]
        n = prefilter_n()
        info: dict = {"n": n} if n else {}
        cands: list[list[int]] | None = None
        sims: list[list[float]] | None = None
        if n and n < len(order):
            try:
                cands, sims = self._candidates(d, queries, n)
            except Exception as exc:  # noqa: BLE001  埋め込みが使えなくても答えは止めない（全塊に戻す）
                info["fallback"] = f"{type(exc).__name__}: {exc}"[:200]
                cands = sims = None

        def rerank_one(j: int) -> list[float]:
            if cands is None:
                return self._rerank(queries[j], docs)
            got = self._rerank(queries[j], [docs[i] for i in cands[j]])
            full = [0.0] * len(order)
            for i, s in zip(cands[j], got):
                full[i] = s
            return full

        if len(queries) == 1:
            score_lists = [rerank_one(0)]
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(len(queries)) as ex:
                score_lists = list(ex.map(rerank_one, range(len(queries))))
        # 並べる鍵：並べ替えた塊はその点、絞りで落ちた塊は並べ替えた塊すべての下に bge-m3 の近さの順で置く
        if cands is None:
            keys = score_lists
        else:
            keys = []
            for j, sl in enumerate(score_lists):
                inside = set(cands[j])
                keys.append([sl[i] if i in inside else sims[j][i] - 2.0 for i in range(len(order))])
            info["reranked"] = [len(c) for c in cands]
        sc = {u: max(sl[i] for sl in score_lists) for i, u in enumerate(order)}
        key = {u: max(k[i] for k in keys) for i, u in enumerate(order)}
        if len(keys) == 1:
            ranking = pairup(sorted(order, key=lambda u: -key[u]))
        else:
            # それぞれの検索の順位を交互に取る（点の最大で 1 つに並べると、片方の検索のいちばん良い塊が上位から押し出された）
            pos = {u: i for i, u in enumerate(order)}
            per = [sorted(order, key=lambda u, k=k: -k[pos[u]]) for k in keys]
            merged, seen = [], set()
            for i in range(len(order)):
                for r in per:
                    if r[i] not in seen:
                        seen.add(r[i])
                        merged.append(r[i])
            ranking = pairup(merged)
        picked = _with_definitions(ranking[:top_k], key)
        results = [result(u, sc[u]) for u in picked]
        out = {"results": results, "context": "", "knowledge_mode": "units_v2", "ranking": ranking, "queries": queries}
        if info:
            out["prefilter"] = info
        return out


_MAT_RE = re.compile(r"\[\s*\[.*?\]\s*\]|\\begin\{[pbv]?matrix\}.*?\\end\{[pbv]?matrix\}", re.S)
_TUPLE_RE = re.compile(r"[(（]\s*[-−]?[\d./√]+(?:\s*[,，]\s*[-−]?[\w./√]+)+\s*[)）]")


def strip_numbers(q: str) -> str:
    """検索語から具体的な行列・ベクトル・数を外す（数の多い例題に引き寄せられた：「2A − 3B は？」で余因子の例題）。"""
    t = _MAT_RE.sub(" ", q or "")
    t = _TUPLE_RE.sub(" ", t)
    t = re.sub(r"(?<![A-Za-z])[-−]?\d+(?:[./]\d+)?(?![\dA-Za-z次行列個])", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t or (q or "")


def _with_definitions(picked: list[str], sc: dict, extra: int = 2) -> list[str]:
    """例題・解答・例が当たったら、同じ小見出しの定義・定理・説明のうち点の高いものを、すぐ後ろに足す（最大 extra 個）。
    同じ節に着いても例題だけを拾い、定義・定理が入らなかった（「真ん中の項がマイナスなのはなぜ？」で例題3.1 だけ）。"""
    d = data()
    out, added = [], 0
    have = set(picked)
    for u in picked:
        out.append(u)
        if added >= extra or d["by"][u].get("kind") not in ("例題", "解答", "例"):
            continue
        sub, sec = d["by"][u].get("subsection", ""), d["by"][u].get("section", "")
        cands = [v for v in d["order"] if v not in have and d["by"][v].get("subsection", "") == sub
                 and d["by"][v].get("section", "") == sec and d["by"][v].get("kind") in ("定義", "定理", "説明")]
        if cands:
            best = max(cands, key=lambda v: sc.get(v, 0))
            out.append(best)
            have.add(best)
            added += 1
    return out


def _doc_text(d: dict, uid: str) -> str:
    """並べ替えに渡す文。塊の本文の前に、節・小見出し・番号（定理2.4 など）を付ける。
    本文が短く数式ばかりの塊（定理2.4 の (A|E) など）は、本文だけでは質問の言葉と結びつかなかった（116 問の監査）。
    TUTOR_UNIT_HEADINGS=0 で本文だけに戻す。"""
    text = d["by"][uid].get("text", "")
    if os.environ.get("TUTOR_UNIT_HEADINGS", "1") == "0":
        return text
    loc = d["loc"][uid]
    head = "／".join(x for x in [loc.get("sec_title"), loc.get("sub"), loc.get("label") or d["by"][uid].get("kind", "")] if x)
    return f"{head}\n{text}" if head else text


EMBED_MODEL = os.environ.get("TUTOR_PREFILTER_EMBED_MODEL", "BAAI/bge-m3")
_VEC_LOCK = threading.Lock()
_VEC: dict = {}


def _float_env(name: str, default: float, low: float) -> float:
    try:
        return max(low, float(os.environ.get(name, "") or default))
    except ValueError:
        return default


QUERY_EMBED_TIMEOUT_SEC = _float_env("TUTOR_PREFILTER_QUERY_TIMEOUT_SEC", 5.0, 0.5)
# 埋め込みに失敗したら、この秒数のあいだは絞り込みを使わず、すぐ全塊に戻す（検索のたびに失敗を待たない）
EMBED_COOLDOWN_SEC = _float_env("TUTOR_PREFILTER_COOLDOWN_SEC", 60.0, 0.0)
_DOWN: dict = {"until": 0.0}


def _embed_failed() -> None:
    import time

    _DOWN["until"] = time.monotonic() + EMBED_COOLDOWN_SEC


def _embed_ok() -> None:
    import time

    if time.monotonic() < _DOWN["until"]:
        raise RuntimeError("embeddings recently failed (cooldown)")


class VectorsNotReady(RuntimeError):
    """塊の埋め込みを別のスレッドが作っている途中（待たずに全塊に戻すため）。"""


def _vectors_path() -> Path:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", EMBED_MODEL).strip("_").lower()
    return units_path().with_name(f"unit_vectors_{slug}.npz")


def unit_vectors(d: dict, embed=None, wait: bool = True):
    """全塊の埋め込み（正規化済み、d["order"] の順）。並べ替えに渡す文（_doc_text）を埋め込む。
    塊の文が変わったら作り直す（文の SHA-256 で見分ける）。units_v2.json の隣に保存し、次からは読むだけにする。
    wait=False（検索から）：保存から読めないときは検索の中では作らず、別のスレッドで作り始めて VectorsNotReady にする。
    別のスレッドが作っている途中でも VectorsNotReady、少し前に作るのに失敗していれば例外にして、
    待たずに全塊の並べ替えに戻れるようにする（起動時の用意 warm は wait=True）。"""
    import hashlib

    import numpy as np

    docs = [_doc_text(d, u) for u in d["order"]]
    sha = hashlib.sha256(("\x1e".join([EMBED_MODEL, *docs])).encode("utf-8")).hexdigest()
    if _VEC.get("sha") == sha:
        return _VEC["v"]
    if not _VEC_LOCK.acquire(blocking=wait):
        raise VectorsNotReady("unit vectors are being built")
    try:
        if _VEC.get("sha") == sha:
            return _VEC["v"]
        p = _vectors_path()
        v = None
        try:
            with open(p, "rb") as f, np.load(f) as z:
                if str(z["sha"]) == sha and z["v"].shape == (len(docs), z["v"].shape[1]):
                    v = z["v"]
        except Exception:  # noqa: BLE001  無い・壊れた保存（BadZipFile なども）は作り直す
            v = None
        if v is None:
            if not wait:
                # 検索の中では作らない（全塊の埋め込みは時間がかかる）。別のスレッドで 1 回だけ作り始めて、今回は全塊に戻す
                _embed_ok()
                _build_in_background(d, embed)
                raise VectorsNotReady("unit vectors are not built yet (building in background)")
            try:
                v = np.asarray((embed or _vllm_embed)(docs), dtype=np.float32)
            except Exception:
                _embed_failed()
                raise
            if v.ndim != 2 or v.shape[0] != len(docs):
                _embed_failed()
                raise RuntimeError(f"unit embeddings shape {v.shape}")
            v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
            try:
                tmp = p.with_name(p.stem + ".tmp.npz")
                np.savez(tmp, sha=np.array(sha), v=v)
                os.replace(tmp, p)
            except OSError:
                pass  # 保存できなくても（/app/data は読むだけ）、この起動中はメモリのものを使う
        _VEC.update(sha=sha, v=v)
        return v
    finally:
        _VEC_LOCK.release()


_BUILDING = threading.Event()


def _build_in_background(d: dict, embed=None) -> None:
    """塊の埋め込みを別のスレッドで作る。作っている途中なら何もしない（同時に 1 つだけ）。"""
    if _BUILDING.is_set():
        return
    _BUILDING.set()

    def run():
        try:
            unit_vectors(d, embed, wait=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  [units] 塊の埋め込みを作れませんでした（検索は全塊の並べ替えのまま）: {type(exc).__name__}: {exc}"[:300], flush=True)
        finally:
            _BUILDING.clear()

    try:
        threading.Thread(target=run, name="unit-vectors", daemon=True).start()
    except Exception:  # noqa: BLE001  スレッドを起こせなければ、印を下ろして次の検索でまた試す
        _BUILDING.clear()
        raise


def _vllm_embed(texts: list[str], timeout: float | None = None) -> list[list[float]]:
    """本番の DeepRAGSearcher・関連問題と同じ経路（LiteLLM の /v1/embeddings）で埋め込む。"""
    import deeprag_search as DS

    out: list[list[float]] = []
    for i in range(0, len(texts), 32):
        res = DS._http_json_post(f"{DS.LLM_BASE_URL.rstrip('/')}/v1/embeddings",
                                 {"model": EMBED_MODEL, "input": texts[i:i + 32], "encoding_format": "float"},
                                 headers={"Authorization": f"Bearer {DS.LLM_API_KEY}"}, timeout=timeout or DS.EMBED_TIMEOUT_SEC)
        out += [x["embedding"] for x in sorted(res["data"], key=lambda x: x.get("index", 0))]
    if len(out) != len(texts):
        raise RuntimeError(f"embeddings: {len(out)} != {len(texts)}")
    return out


def _vllm_rerank(query: str, docs: list[str]) -> list[float]:
    """本番の DeepRAGSearcher と同じ経路（vllm-manager /rerank）で、全文書の点数を返す。"""
    import deeprag_search as DS

    payload = {"model": os.environ.get("TUTOR_RERANK_MODEL", "cl-nagoya/ruri-v3-reranker-310m"),
               "query": query, "documents": docs}
    url = f"{DS.VLLM_MANAGER_URL.rstrip('/')}/rerank"
    last = None
    for headers in ({"Authorization": f"Bearer {DS.VLLM_MANAGER_TOKEN}"},
                    {"Authorization": f"Bearer {DS.LLM_API_KEY}"}):
        try:
            res = DS._http_json_post(url, payload, headers=headers, timeout=DS.RERANK_TIMEOUT_SEC)
            out = [0.0] * len(docs)
            for r in res.get("results") or []:
                i = int(r["index"])
                if i < len(out):
                    out[i] = float(r["relevance_score"])
            return out
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise RuntimeError(f"rerank failed: {last}") from last  # 原因を残す（混雑・故障の見分けに使う）
