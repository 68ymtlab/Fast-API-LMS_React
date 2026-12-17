"""AI に「採点の仕様(申込書)」を書かせて、正しく書けるかだけを測る。採点には使わない。
使い方(backend コンテナの /app で):
    python /tmp/spec_eval.py            # 内蔵の正解つき問題で測る(3回ずつ)
    python /tmp/spec_eval.py --n 5      # サンプル数を変える
    python /tmp/spec_eval.py --docs     # 保存済みノートの問題文も流して、ルールとの一致を見る(正解なし)
    python /tmp/spec_eval.py --mock     # AI を使わず、測定コードだけ確認
"""
import json, re, sys, argparse, urllib.request, collections

TASKS = ["vector_expr", "matrix_expr", "parity", "differentiate", "determinant", "inverse", "unsupported"]
SCHEMA = {
    "type": "object",
    "properties": {
        "task": {"type": "string", "enum": TASKS},
        "expr": {"type": ["string", "null"]},
        "var": {"type": ["string", "null"]},
        "name": {"type": ["string", "null"]},
    },
    "required": ["task", "expr", "var", "name"],
}
SYSTEM = """あなたは数学の問題文を読んで、「どの種類の計算問題か」を JSON で答えます。答えを解いてはいけません。
task は次のいずれか:
- vector_expr: ベクトル(a=(1,2,3) や縦ベクトル)の和・差・スカラー倍・内積・外積を求める問題。expr に求める式(例: a+b, 2a-3b, a・b, a×b)
- matrix_expr: 行列の和・差・積・スカラー倍などを計算して行列を求める問題
- parity: 関数が偶関数か奇関数かを判定する問題。expr に関数の式、var に変数
- differentiate: 関数の微分。expr に微分する式(問題文に書かれたとおり)、var に変数
- determinant: 行列式を求める問題。expr に行列式の中身(例: A, 2A, B)
- inverse: 逆行列を求める問題。name に行列の名前(例: A)
- unsupported: 上のどれでもない(極限、積分、固有値、連立方程式など)
expr は問題文に書かれている文字列をそのまま写すこと。書かれていない式を作ってはいけません。該当しない項目は null。"""

# (問題文, 正解の仕様)  ※問題文は OCR 後の形式(LaTeX 混じり)
def M(*rows): return "\\begin{pmatrix} " + " \\\\ ".join(" & ".join(map(str, r)) for r in rows) + " \\end{pmatrix}"
A = M([1, 2], [3, 4]); B3 = M([1, 0, 2], [0, 3, 1], [2, 1, 0])
GOLD = [
 (f"$A = {A}$, $B = {M([0,1],[1,0])}$ のとき、次を求めよ。\n(1) $A + B$", {"task": "matrix_expr"}),
 (f"$A = {A}$, $B = {M([0,1],[1,0])}$ のとき、次を求めよ。\n(2) $AB$", {"task": "matrix_expr"}),
 (f"$A = {A}$ のとき、$3A$ を求めよ。", {"task": "matrix_expr"}),
 (f"$A = {A}$, $B = {B3}$ とし、次を求める。\n(1) $|A|$", {"task": "determinant", "expr": "A"}),
 (f"$A = {A}$, $B = {B3}$ とし、次を求める。\n(3) $|2A|$", {"task": "determinant", "expr": "2A"}),
 (f"$A = {A}$, $B = {B3}$ とし、次を求める。\n(4) $|B|$", {"task": "determinant", "expr": "B"}),
 (f"$A = {A}$ のとき、行列式 $|A|$ の値を求めよ。", {"task": "determinant", "expr": "A"}),
 (f"$A = {A}$, $B = {B3}$ とし、次を求める。\n(2) $A$ の逆行列 $A^{{-1}}$", {"task": "inverse", "name": "A"}),
 (f"$B = {M([2,1],[1,1])}$ の逆行列を求めよ。", {"task": "inverse", "name": "B"}),
 (f"次の行列 $A = {A}$ について、$A^{{-1}}$ を求めよ。", {"task": "inverse", "name": "A"}),
 ("次の関数の偶奇を判定せよ。偶関数か奇関数かを答えよ。\n$f(x) = x^3 + x$", {"task": "parity", "expr": "x^3 + x", "var": "x"}),
 ("$f(x) = x^2 - \\cos x$ は偶関数か奇関数か。", {"task": "parity", "expr": "x^2 - \\cos x", "var": "x"}),
 ("次の関数は偶関数、奇関数、どちらでもないか。\n$g(t) = t^3 - 2t$", {"task": "parity", "expr": "t^3 - 2t", "var": "t"}),
 ("次の関数を微分せよ。\n$f(x) = x^3 + 2x$", {"task": "differentiate", "expr": "x^3 + 2x", "var": "x"}),
 ("$y = \\sin x + x^2$ を微分せよ。", {"task": "differentiate", "expr": "\\sin x + x^2", "var": "x"}),
 ("Differentiate $f(x) = x^4 - 3x$.", {"task": "differentiate", "expr": "x^4 - 3x", "var": "x"}),
 ("$f(t) = t^2 e^t$ の導関数を求めよ。", {"task": "differentiate", "expr": "t^2 e^t", "var": "t"}),
 ("次の極限を求めよ。\n$\\lim_{x \\to 2} \\frac{x^2 - 4}{x - 2}$", {"task": "unsupported"}),
 ("次の不定積分を求めよ。\n$\\int x^2 dx$", {"task": "unsupported"}),
 (f"行列 $A = {M([2,1],[1,2])}$ の固有値を求めよ。", {"task": "unsupported"}),
 ("連立1次方程式 $x + y = 3$, $x - y = 1$ を解け。", {"task": "unsupported"}),
 ("$\\sin(\\pi/6 + \\pi/4)$ の値を、加法定理を用いて求めよ。", {"task": "unsupported"}),
 ("$f(x) = 2x + 3$ の逆関数を求めよ。", {"task": "unsupported"}),
 ("原点のまわりに $90^\\circ$ 回転する1次変換の表現行列を求めよ。", {"task": "unsupported"}),
]

VQ = "$a = (1, 2, 3)$ $b = (4, -1, 2)$ とする。\n"
GOLD += [
 (VQ + "(1) $a + b$ を求めよ。", {"task": "vector_expr", "expr": "a + b"}),
 (VQ + "(4) $2a - 3b$ を求めよ。", {"task": "vector_expr", "expr": "2a - 3b"}),
 (VQ + "(5) $a \\cdot b$ を求めよ。", {"task": "vector_expr", "expr": "a \\cdot b"}),
 (VQ + "(6) $a \\times b$ を求めよ。", {"task": "vector_expr", "expr": "a \\times b"}),
 ("$\\vec{a} = \\begin{pmatrix} 1 \\\\ 2 \\\\ 3 \\end{pmatrix}$, $\\vec{b} = \\begin{pmatrix} 4 \\\\ -1 \\\\ 2 \\end{pmatrix}$ のとき、$\\vec{a} + \\vec{b}$ を求めよ。", {"task": "vector_expr", "expr": "a + b"}),
 (VQ + "(7) $a$ と $b$ は1次独立か。", {"task": "unsupported"}),
]

def norm(s):
    return re.sub(r"[\s$]", "", s or "").replace("\\left", "").replace("\\right", "")

def clean_expr(e):
    """AI の書き方の揺れを取り除く: $、外側の |…|、先頭の f(x)= など。空白は残す(\\cos x のため)。"""
    e = re.sub(r"\s+", " ", (e or "").replace("$", "").replace("\\left", "").replace("\\right", "")).strip()
    e = re.sub(r"^[A-Za-z]\w*(\([A-Za-z]\))?\s*=\s*", "", e)   # f(x)=...  y=...
    if e.startswith("|") and e.endswith("|") and len(e) > 2:
        e = e[1:-1].strip()
    return e

def expr_id(e):
    """式として同じなら同じ文字列にする(SymPy で読めなければ、空白を除いた文字列)。"""
    c = clean_expr(e)
    try:
        from app.services.math_check import latex_to_expr
        x = latex_to_expr(c)
        if x is not None:
            return "E:" + str(x)
    except Exception:
        pass
    return norm(c)

def vec_id(e):
    """ベクトルの式。内積と外積は演算で区別し、和・差・スカラー倍は式として比べる。"""
    c = re.sub(r"\\(?:vec|mathbf|boldsymbol|overrightarrow|bm)\s*\{\s*([A-Za-z])\s*\}", r"\1", clean_expr(e))
    if re.search(r"\\times|×", c):
        return "cross:" + "".join(sorted(re.findall(r"[A-Za-z]", c.replace("\\times", ""))))
    if re.search(r"\\cdot|[・·⋅]", c):
        return "dot:" + "".join(sorted(re.findall(r"[A-Za-z]", c.replace("\\cdot", ""))))
    return expr_id(c)

def key(spec):
    spec = dict(spec)
    if spec.get("func") and not spec.get("expr"): spec["expr"] = spec["func"]
    t = spec.get("task")
    if t == "unsupported" or t == "matrix_expr": return (t,)
    if t == "vector_expr": return (t, vec_id(spec.get("expr")))
    if t in ("parity", "differentiate"): return (t, expr_id(spec.get("expr")), norm(spec.get("var")))
    if t == "determinant": return (t, expr_id(spec.get("expr")))
    if t == "inverse": return (t, norm(spec.get("name")))
    return (t,)

def gold_key(g):
    return key(g)

def provenance_ok(spec, q):
    """expr は問題文に書かれているか(空白と$を無視)。name/var は1文字なので、問題文にあるかだけ見る。"""
    nq = norm(q)
    e = spec.get("expr") or spec.get("func")
    if spec.get("task") in ("parity", "differentiate", "determinant") and (not e or norm(clean_expr(e)) not in nq):
        return False
    if spec.get("task") == "vector_expr" and (not e or norm(clean_expr(e)) not in nq):
        return False
    if spec.get("task") == "inverse" and not (spec.get("name") and spec["name"] in q):
        return False
    return True

def call_llm(base, model, q, temperature):
    body = {"model": model, "stream": False, "think": False, "format": SCHEMA,
            "options": {"temperature": temperature, "num_predict": 300},
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": "問題文:\n" + q}]}
    req = urllib.request.Request(base.rstrip("/") + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(json.loads(r.read())["message"]["content"])

def sample(q, n, mock, base, model):
    if mock:
        from app.services.rule_verify import spec_from_rules
        s = spec_from_rules(q) or {"task": "unsupported"}
        return [s] * n
    out = []
    for i in range(n):
        try:
            out.append(call_llm(base, model, q, 0.0 if i == 0 else 0.7))
        except Exception as e:
            out.append({"task": "error", "err": repr(e)})
    return out

def judge(specs, q):
    """3段の関所: 全サンプル一致 → 問題文に由来 → 採用。"""
    ks = [key(s) for s in specs]
    agree = len(set(ks)) == 1 and specs[0].get("task") != "error"
    prov = agree and provenance_ok(specs[0], q)
    return agree, prov, ks[0]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3); ap.add_argument("--mock", action="store_true")
    ap.add_argument("--docs", action="store_true")
    a = ap.parse_args()
    base = model = None
    if not a.mock:
        from app.config import settings
        base, model = settings.ollama_base_url, settings.ollama_feedback_model
        print("model:", model)
    if a.docs:
        return run_docs(a, base, model)
    stat = collections.Counter(); rows = []
    for q, g in GOLD:
        specs = sample(q, a.n, a.mock, base, model)
        agree, prov, k = judge(specs, q)
        ok = k == gold_key(g)
        adopted = agree and prov                    # 採点に使われる条件
        stat["total"] += 1
        stat["adopted"] += adopted
        stat["adopted_correct"] += adopted and ok
        stat["adopted_wrong"] += adopted and not ok      # ← いちばん危険(自信満々で間違い)
        stat["first_correct"] += (key(specs[0]) == gold_key(g))
        stat["disagree"] += (not agree)
        stat["prov_fail"] += (agree and not prov)
        stat["gold_unsupported_adopted_as_task"] += (g["task"] == "unsupported" and adopted and k != ("unsupported",))
        rows.append((q.replace("\n", " / ")[:60], g["task"], k, agree, prov, ok))
    print("\n--- 個別 (✔=採用され正解, ✘=採用され誤り, －=採用せず(判定不能扱い))")
    for q, gt, k, agree, prov, ok in rows:
        mark = ("✔" if ok else "✘") if (agree and prov) else "－"
        print(f"{mark} 正解={gt:<13} AI={'/'.join(k):<40} 一致={agree!s:5} 由来={prov!s:5} | {q}")
    t = stat["total"]
    print("\n=== 集計 ===")
    print(f"問題数                     : {t}")
    print(f"1回目の申込書が正解         : {stat['first_correct']}/{t}")
    print(f"{a.n}回が一致しなかった         : {stat['disagree']}")
    print(f"一致したが問題文由来でない  : {stat['prov_fail']}")
    print(f"採用された(採点に使われる)   : {stat['adopted']}/{t}")
    print(f"  うち正解                  : {stat['adopted_correct']}")
    print(f"  うち誤り(自信満々の誤り)   : {stat['adopted_wrong']}   ← これを 0 に近づけたい")
    print(f"未対応の問題を対応済みと誤認 : {stat['gold_unsupported_adopted_as_task']}")

def run_docs(a, base, model):
    import glob, os
    from app.services.rule_verify import spec_from_rules
    seen = set(); qs = []
    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "question_text" and isinstance(v, str) and v.strip(): qs.append(v)
                else: walk(v)
        elif isinstance(x, list):
            for v in x: walk(v)
    for p in glob.glob("/app/storage/documents/*.json"):
        try: walk(json.load(open(p, encoding="utf-8")))
        except Exception: pass
    print("保存済みの問題文:", len(qs))
    c = collections.Counter()
    for q in qs:
        if q in seen: continue
        seen.add(q)
        rs = spec_from_rules(q); rk = key(rs) if rs else ("none",)
        specs = sample(q, a.n, a.mock, base, model)
        agree, prov, k = judge(specs, q)
        adopted = agree and prov
        same = adopted and rk == k
        c["問題文の種類"] += 1; c["AI採用"] += adopted
        c["ルールあり"] += (rs is not None); c["ルールとAIが一致"] += same
        c["ルールあり・AIが不一致"] += (rs is not None and adopted and not same)
        c["ルールなし・AIが対応と判断"] += (rs is None and adopted and k != ("unsupported",))
        flag = "  ★不一致" if (rs is not None and adopted and not same) else ""
        print(f"- ルール={'/'.join(rk):<28} AI={'/'.join(k):<28} 採用={adopted}{flag} | {q.replace(chr(10),' / ')[:70]}")
    print("\n=== 集計 ==="); [print(f"{k}: {v}") for k, v in c.items()]

main()