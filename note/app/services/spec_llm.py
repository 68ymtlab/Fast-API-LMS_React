"""LLM に「採点の仕様書」を書かせ、ルールの仕様書と突き合わせて、SymPy で採点する。

LLM が決めるのは「何の問題か」だけ。○×は必ず JUDGES(SymPy)が決める。
安全のための決まり:
  ・LLM の仕様書は、(a) 複数回書かせて一致し、(b) 式が問題文の最後の行に実在するときだけ採用する
  ・ルールの仕様書もあるときは、両者が一致したときだけ採用(食い違えば SymPy では採点しない → AI評価へ)
  ・LLM が使えない/採用できないときは、ルールの仕様書だけで従来どおり採点する
  ・仕様書が無ければ None を返す(= 従来どおり AI評価へ)
どの経路で採点したかは、評価結果の spec_source / confidence に残す。
"""
from __future__ import annotations
import json, logging, os, re, threading, time, urllib.request
from .math_check import latex_to_expr, matrix_definitions, normalize_target, valid_matrix_targets, asked_part
from .rule_verify import spec_from_rules, judge_spec

logger = logging.getLogger(__name__)

# 計時ログ(grep TIMING)。ハンドラは qwen_client 側で設定済み(未設定なら何も出さない)
_tlog = logging.getLogger("notevlm.timing")


def _log_spec(stage: str, started: float, **fields) -> None:
    extra = " ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in fields.items())
    _tlog.info("[TIMING] stage=%s thread=%s seconds=%.2f %s",
               stage, threading.current_thread().name, time.monotonic() - started, extra)

# ルールだけで採点する種類。LLM の仕様書の種類(TASKS)に無いので、LLM と突き合わせると、必ず
# 「食い違い」になって SymPy で採点されなくなる。そのため、LLM は呼ばず、ルールの仕様書をそのまま使う
_RULE_ONLY_TASKS = ("integrate",)

TASKS = ["vector_expr", "matrix_expr", "parity", "differentiate", "determinant", "inverse", "unsupported"]
SCHEMA = {
    "type": "object",
    "properties": {
        "task": {"type": "string", "enum": TASKS},
        "expr": {"type": ["string", "null"]},
        "var": {"type": ["string", "null"]},
        "name": {"type": ["string", "null"]},
        "targets": {"type": ["array", "null"], "items": {"type": "string"}},
    },
    "required": ["task", "expr", "var", "name", "targets"],
}
SYSTEM = """あなたは数学の問題文を読んで、「どの種類の計算問題か」を JSON で答えます。答えを解いてはいけません。
task は次のいずれか:
- vector_expr: ベクトル(a=(1,2,3) や縦ベクトル)の和・差・スカラー倍・内積・外積を求める問題。expr に求める式(例: a+b, 2a-3b, a・b, a×b)
- matrix_expr: 行列の和・差・積・スカラー倍などを計算して行列を求める問題。targets に、求める行列の式をすべて、
  問題文に書かれたとおりに写す(例: 「積 AB と BA を求めよ」→ ["AB", "BA"]、「A+B を求めよ」→ ["A+B"])。
  行列を求めない問い(「AB = BA かどうか答えよ」など)は targets に入れない
- parity: 関数が偶関数か奇関数かを判定する問題。expr に関数の式、var に変数
- differentiate: 関数の微分。expr に微分する式(問題文に書かれたとおり)、var に変数
- determinant: 行列式を求める問題。expr に行列式の中身(例: A, 2A, B)
- inverse: 逆行列を求める問題。name に行列の名前(例: A)
- unsupported: 上のどれでもない(極限、積分、固有値、連立方程式など)
expr は問題文に書かれている文字列をそのまま写すこと。書かれていない式を作ってはいけません。式は問題文の最後の行から写すこと。
迷うとき、判断できないときは unsupported と答えること。該当しない項目は null(matrix_expr 以外の targets も null)。"""

_EXPR_TASKS = ("parity", "differentiate", "determinant", "vector_expr")
_VEC_MARK = r"\\(?:vec|mathbf|boldsymbol|overrightarrow|bm)\s*\{\s*([A-Za-z])\s*\}"


# ---------- 書き方の揺れをならす ----------
def norm(s):
    return re.sub(r"[\s$]", "", s or "").replace("\\left", "").replace("\\right", "")


def clean_expr(e):
    """$、外側の |…|、先頭の f(x)= などを取り除く。空白は残す(\\cos x のため)。"""
    e = re.sub(r"\s+", " ", (e or "").replace("$", "").replace("\\left", "").replace("\\right", "")).strip()
    e = re.sub(r"^[A-Za-z]\w*(\([A-Za-z]\))?\s*=\s*", "", e)
    if e.startswith("|") and e.endswith("|") and len(e) > 2:
        e = e[1:-1].strip()
    return e


def expr_id(e):
    """式として同じなら同じ文字列。SymPy で読めなければ、空白を除いた文字列。"""
    c = clean_expr(e)
    x = latex_to_expr(c)
    return "E:" + str(x) if x is not None else norm(c)


def vec_id(e):
    c = re.sub(_VEC_MARK, r"\1", clean_expr(e))
    if re.search(r"\\times|×", c):
        return "cross:" + "".join(sorted(re.findall(r"[A-Za-z]", c.replace("\\times", ""))))
    if re.search(r"\\cdot|[・·⋅]", c):
        return "dot:" + "".join(sorted(re.findall(r"[A-Za-z]", c.replace("\\cdot", ""))))
    return expr_id(c)


def key(spec):
    """仕様書どうしを比べるための鍵(種類と、種類ごとの肝心な欄)。"""
    spec = dict(spec)
    if spec.get("func") and not spec.get("expr"):
        spec["expr"] = spec["func"]
    t = spec.get("task")
    if t == "matrix_expr": return (t, _targets_id(spec))
    if t == "unsupported": return (t,)
    if t == "vector_expr": return (t, vec_id(spec.get("expr")))
    if t in ("parity", "differentiate"): return (t, expr_id(spec.get("expr")), norm(spec.get("var")))
    if t == "determinant": return (t, expr_id(spec.get("expr")))
    if t == "inverse": return (t, norm(spec.get("name")))
    return (t,)


def _targets_id(spec):
    """求めるもの(行列の式)の集まりを、順番と書き方の揺れによらない形にする。無ければ None"""
    ts = spec.get("targets")
    if not ts or not isinstance(ts, list):
        return None
    return tuple(sorted({normalize_target(t) for t in ts if isinstance(t, str) and t.strip()})) or None


def _stands_alone(expr, text):
    """expr が text の中に、前後に式の続きのない形で現れるか(「A^2」の中の「A」は当てはまらない)"""
    pat = r"(?<![A-Za-z0-9\\^_{+\-])" + re.escape(expr) + r"(?![A-Za-z0-9^_{(\[+\-])"
    return re.search(pat, text) is not None


def last_line(q):
    return q.strip().split("\n")[-1]


def provenance_ok(spec, q):
    """式・行列の名前が、問題文の最後の行(その設問の行)に実在するか。"""
    ll = norm(last_line(q))
    e = spec.get("expr") or spec.get("func")
    t = spec.get("task")
    if t in _EXPR_TASKS:
        c = re.sub(_VEC_MARK, r"\1", clean_expr(e)) if t == "vector_expr" else clean_expr(e)
        ll2 = re.sub(_VEC_MARK, r"\1", last_line(q)) if t == "vector_expr" else last_line(q)
        return bool(e) and norm(c) in norm(ll2)
    if t == "inverse":
        return bool(spec.get("name")) and spec["name"] in last_line(q)
    if t == "matrix_expr" and spec.get("targets"):
        # 求めるものが、問題文の最後の行に「独立した式として」書かれていて、定義された行列の名前だけでできていること。
        # 「A^2 を求めよ」の A や、「AB^{-1}」の AB のように、式の一部だけを写したものは認めない
        # 確かめる範囲は「…を求め」の部分(行列の定義「A = (…)」の中の A を、求めるものと取り違えないため)
        tid = _targets_id(spec)
        part = asked_part(q)
        ll = normalize_target(part if part is not None else last_line(q))
        return (bool(tid) and valid_matrix_targets(list(tid), matrix_definitions(q))
                and all(_stands_alone(x, ll) for x in tid))
    return True


# ---------- LLM の呼び出し ----------
def make_llm_caller(base_url: str, model: str, timeout: int = 60):
    """call(question_text, temperature) -> 仕様書の辞書。失敗したら例外。"""
    def call(q, temperature):
        body = {"model": model, "stream": False, "think": False, "format": SCHEMA,
                "options": {"temperature": temperature, "num_predict": 300},
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": "問題文:\n" + q}]}
        req = urllib.request.Request(base_url.rstrip("/") + "/api/chat", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        t0 = time.monotonic()
        # 採点全体の期限までしか待たない(期限を過ぎていたら、呼ばない)
        from .safe_expr import time_left
        left = time_left()
        wait = timeout if left is None else min(timeout, left)
        if wait <= 1:
            raise TimeoutError("採点全体の期限を過ぎたため、仕様書を作りません")
        try:
            with urllib.request.urlopen(req, timeout=wait) as r:
                raw = json.loads(r.read())
        except Exception:
            _log_spec("spec:llm_call", t0, temperature=temperature, status="error")
            raise
        # load が大きい → モデルの入れ替わり。gen_tokens が num_predict(300)に達したら出力が切れている
        _log_spec("spec:llm_call", t0, temperature=temperature, status="ok",
                  load=(raw.get("load_duration") or 0) / 1e9, gen_tokens=raw.get("eval_count", "-"))
        return json.loads(raw["message"]["content"])
    return call


_CACHE: dict = {}


def write_spec(q, call, n=3):
    """LLM に仕様書を n 回書かせ、関所を通れば (仕様書, "ok")。通れなければ (None, 理由)。
    理由: error(呼び出し失敗) / unstable(回ごとに違う) / provenance(式が問題文に無い)"""
    ck = (q, n)
    if ck in _CACHE:
        return _CACHE[ck]
    from .safe_expr import deadline_passed
    specs = []
    for i in range(n):
        if deadline_passed():
            return None, "deadline"          # 期限切れ(覚えておかない。次の採点では、また作る)
        try:
            specs.append(call(q, 0.0 if i == 0 else 0.7))
        except Exception as exc:
            logger.warning("仕様書の作成に失敗: %s", exc)
            return None, ("deadline" if deadline_passed() else "error")
    try:
        keys = [key(s) for s in specs]
    except Exception:
        return None, "error"
    if len(set(keys)) != 1:
        out = (None, "unstable")
    elif not provenance_ok(specs[0], q):
        out = (None, "provenance")
    else:
        out = (specs[0], "ok")
    _CACHE[ck] = out
    if len(_CACHE) > 500:
        _CACHE.clear()
    return out


def to_judge_spec(llm, q):
    """LLM の仕様書を、判定器が受け取る形にする。作れなければ None。"""
    t = llm.get("task")
    if t == "unsupported" or t not in ("vector_expr", "matrix_expr", "parity", "differentiate", "determinant", "inverse"):
        return None
    if t == "matrix_expr":
        tid = _targets_id(llm)
        return {"task": t, "question": q, "targets": list(tid)} if tid else {"task": t, "question": q}
    if t == "inverse":
        return {"task": t, "name": llm["name"], "question": q} if llm.get("name") else None
    expr = clean_expr(llm.get("expr"))
    if not expr:
        return None
    if t == "vector_expr":
        return {"task": t, "expr": re.sub(_VEC_MARK, r"\1", expr), "question": q}
    if t == "determinant":
        return {"task": t, "expr": expr, "question": q}
    var = (llm.get("var") or "").strip()
    if not var:
        return None
    if t == "parity":
        return {"task": t, "func": expr, "var": var}
    return {"task": t, "expr": expr, "var": var}


def decide(rule, llm, reason, q):
    """(採点に使う仕様書, 経路, 確度) を決める。使えなければ (None, 理由, None)。
    経路: rule+llm(両者一致) / llm(LLMのみ) / rule(ルールのみ)
    確度: confirmed(確定) / estimated(推定) / rule(従来どおりのルール)"""
    if rule and rule.get("task") in _RULE_ONLY_TASKS:
        return rule, "rule", "rule"              # 積分など: ルールだけで採点する(LLM とは突き合わせない)
    if rule and llm:
        if key(rule) == key(llm):
            return rule, "rule+llm", "confirmed"
        if rule.get("task") == llm.get("task") == "matrix_expr":
            if _targets_id(llm) is None:
                # LLM は種類だけ答え、求めるものを書かなかった → 種類の一致で、ルールの仕様書を使う(前からの動き)
                return rule, "rule+llm", "confirmed"
            if _targets_id(rule) is not None and set(_targets_id(llm)) < set(_targets_id(rule)):
                # LLM が求めるものの一部を書き落とした → ルールが並びとして読んだ求めるものを使う(確定ではなくルール扱い)
                return rule, "rule", "rule"
            if _targets_id(rule) is None:
                # ルールは求めるものを読めず、LLM だけが読めた(3回一致・問題文にある・定義された行列)→ 推定として使う
                js = to_judge_spec(llm, q)
                return (js, "llm", "estimated") if js else (None, "llm-unsupported", None)
        return None, "conflict", None            # 食い違い → SymPy では採点しない
    if rule:
        return rule, "rule", "rule"              # LLM が使えない/採用できない → 従来どおり
    if llm:
        js = to_judge_spec(llm, q)
        return (js, "llm", "estimated") if js else (None, "llm-unsupported", None)
    return None, "none:" + str(reason), None


def resolve_problem(pg, call=None):
    """問題ごとの採点。評価辞書(○×)か、None(=従来どおり AI 評価へ)を返す。"""
    t_all = time.monotonic()
    q, idx = pg["question_text"], pg["question_index"]
    rule = spec_from_rules(q)
    llm, reason = None, "disabled"
    t_ws = time.monotonic()
    rule_only = bool(rule) and rule.get("task") in _RULE_ONLY_TASKS
    if rule_only:
        reason = "rule_only"                     # LLM は呼ばない(時間も節約できる)
    elif call is not None and os.environ.get("NOTEVLM_SPEC_LLM", "1") != "0":
        try:
            # ルールがあるときは突き合わせ用に1回だけ。ただし、行列の問題で、ルールが求めるものを読めないときは、
            # LLM の求めるものだけで採点することがあるので、3回書かせて一致を確かめる
            weak_rule = bool(rule) and rule.get("task") == "matrix_expr" and not rule.get("targets")
            llm, reason = write_spec(q, call, 1 if rule and not weak_rule else 3)
        except Exception as exc:
            logger.warning("仕様書の作成で例外: %s", exc)
    write_s = time.monotonic() - t_ws
    spec, source, confidence = decide(rule, llm, reason, q)
    # 仕様書の中身(問題文・答えを元にした式)は、ログに出さない。どの方法で決まったかだけ残す
    logger.warning("仕様書 q%s: rule=%s llm=%s(%s) → %s/%s",
                   idx, bool(rule), bool(llm), reason, source, confidence)
    if spec is None:
        _log_spec("spec:problem", t_all, q=idx, rule=bool(rule), write_spec=write_s, judge=0.0,
                  source=source, judged=False)
        return None
    t_j = time.monotonic()
    ev = judge_spec(idx, spec, pg["solution_steps"])
    judge_s = time.monotonic() - t_j        # SymPy による判定の時間
    if ev is not None:
        ev["spec_source"] = source
        ev["confidence"] = confidence
    _log_spec("spec:problem", t_all, q=idx, rule=bool(rule), write_spec=write_s, judge=judge_s,
              source=source, judged=ev is not None)
    return ev