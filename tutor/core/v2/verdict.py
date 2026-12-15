"""「〜だよね？」「〜でいいよね？」「〜って正しい？」の形の質問（学生の考えを確かめる問い）の結論を、書く前に決める。

なぜ：6 つ目の 120 問と考える量の測定（reports/tutor_eval：hold6_*・effort_*）で、学生の誤解をそのまま肯定する重大な誤りが、
考える量を増やしても残った。h056「a11ã11 − a12ã12 + a13ã13 みたいに真ん中はマイナスをつけて足すんだよね？」は 4 回の実行すべてで
「はい」、h096「P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？」は「はい、成り立ちます」と書いて本文は PDⁿP⁻¹。説明を書く呼び出しは、
学生の言い方（「〜だよね？」）に引きずられたまま、最初の文で結論を決めていた。

流れ：
1. 主張の取り出し（考えさせない JSON）：学生の言い方を外して、確かめる主張を中立の文にする。式で書ける主張は、
   claim_test の小さな式の言葉（setup / given / check）にも書く。
2. 判定（考えさせる呼び出し。仕事は真偽の判定と短い理由だけ）：質問ではなく、中立の主張だけを渡す。
3. 式で書けた主張はコードで確かめる（乱数の行列 8 組）。既定ではモデルの判定が無いときだけコードの判定を使う（code_mode の測定）。
   TUTOR_VERDICT_CODE=override で、コードの判定をモデルの判定の代わりに使う。
4. 判定を説明を書く呼び出しに渡し（最初の文の「はい・いいえ」を指定する）、書いた回答の最初の文が判定と逆なら書き直させる。

TUTOR_VERDICT=0 で止める。考える量は TUTOR_VERDICT_EFFORT（既定 low）。
"""
from __future__ import annotations

import os
import re

from . import claim_test as CT
from . import prompts_v2 as P
from . import thinkcall as TC

# 学生が自分の考えを確かめる言い方（6 つ目の 120 問・銀行 2〜6 の「〜だよね？」の質問で使われた形）
BELIEF_RE = re.compile(
    r"(?:よね|でしょ|じゃない|じゃん|だろ)[うっ]?\s*[？?]|(?:で|って|は)(?:いい|良い|よい|OK|ok|大丈夫|正しい|合ってる|あってる)(?:の|んだよね|よね|かな|ですか)?\s*[？?]"
    r"|(?:ってこと|ということ)(?:だよね|でいい|ですか|なの)?\s*[？?]|同じ(?:こと|もの|意味|結果)?(?:なの|ですか|になる|だよね)?\s*[？?]"
    r"|成り立つ(?:の|よね|ですか)?\s*[？?]|(?:言える|使える|できる|なる|変わる|ある|いる)(?:の|よね|ですか|んですか)?\s*[？?]")

KINDS = ("true", "false", "depends")
KIND_JA = {"true": "正しい", "false": "正しくない", "depends": "条件による"}

EXTRACT_SYSTEM = """あなたは、線形代数の学生の質問から「学生が正しいかどうかを確かめたい主張」を取り出す係です。自分では真偽を判定しません。
JSON だけを書きます。

- claims：はい・いいえで答える問い（「〜だよね？」「〜でいいよね？」「〜って正しい？」「同じ？」「〜できる？」「〜なの？」）ごとに 1 つ、書かれた順に 0〜2 個。
  意味・理由・やり方だけを聞く問い（「なんで？」「どうやるの？」「いくつ？」）は入れない（無ければ空の配列）。
- claim：学生の言い方（「〜だよね」「〜でしょ」「かけ算だし」などの理由づけ）を外し、学生が「はい」と言ってほしい内容そのものを、
  中立の断定文で書く（例：「3 次の行列式を 1 行目で展開すると a11ã11 − a12ã12 + a13ã13 になる（ã1k は (1,k) 余因子）」）。
  記号の意味（ã は余因子、ᵗA は A の転置、→ は矢印 など）と、前提（「P⁻¹AP = D のとき」）を文に入れる。
  学生が否定の形で考えている（「違うよね？」「使えないよね？」）なら、否定の主張のまま書く（「AB と BA は一般に等しくない」）。
  真偽が分かる言い換えをしない（主張を直したり、正しい形に書き換えたりしない）。学生の言葉（行と列、左と右、+ と −、
  どちらを転置するか、数の値）はそのまま使う（「2 行目を置きかえる」を「2 列目」に直さない）。
  学生の理由づけ・前提（「〜になるから」「かけ算だし」）は主張にしない。学生が確かめたい結論（「これが逆行列」）を主張にする。
  学生が「〜は変わる？」と聞いたら「〜は変わる」、「〜でいいの？」なら「〜でよい」のように、問いの向きのまま書く（否定に言い換えない）。
- lead：質問の最初の問いがこの主張の「はい・いいえ」なら true。
- test：主張が「式 = 式」の等しさ（行列・行列式・転置・逆行列・累乗・展開の式）か、質問の数を式に代入した結果のときだけ、次の式の言葉で書く。
  check は「主張が正しければ true になる式」（学生の式をそのまま書く。正しい形に直して書かない）。文字の種類（ベクトル・行列・数）は主張と同じにする。
  ベクトルか数か・定義・名前・図形の種類・「〜は 1 次変換か」「〜は 1 次独立か」のような言葉の主張は書かない。それ以外（定義・用語・言葉の性質・「〜がある」「〜のときがある」）は
  {"setup": [], "given": [], "check": ""}（check を空にする）。
  {"setup": ["名前 = 式", ...], "given": ["前提の式", ...], "check": "主張の式"}
  - setup は上から順の代入。乱数で作る：rand(m, n)（m×n 行列。rand(n) は n 次正方）、rand_inv(n)（正則）、rand_diag(n)（対角）、
    rand_sym(n)（対称）、rand_vec(n)（列ベクトル）、randint()（0 でない整数）。質問に書かれた具体的な行列・ベクトルは [[1,2],[3,4]]・[1,2,3] で書く
    （質問に無い数を入れない。数を自分で計算しない）。
  - 関数：det, inv, T（転置）, tr, rank, adj, cof(A,i,j)（(i,j) 余因子、符号込み）, minor(A,i,j)（(i,j) 小行列式、符号なし）,
    sub(A,i,j)（i 行と j 列を除いた行列）, E(n), O(m,n), dot, cross, norm, eigenvals(A)（固有値の並び）, rot(θ)（回転の行列）,
    sqrt, abs, conj, re, im, exp, cos, sin。A[i,j] は (i,j) 成分（1 から数える）。* は行列の積、** は累乗、I は虚数単位。
  - 決めずに使った文字 n, m, k, t, x, y, z, a, b, c, theta, phi は、試すたびに整数が入る（n, m は 2〜5）。
  - check は主張そのもの（== は行列・数の等しさ）。前提から行列を作るときは、前提を given にも書く（作り方の確かめ）。
  - 例：「1 行目の展開は a11ã11 − a12ã12 + a13ã13」→ {"setup": ["A = rand(3)"], "given": [],
      "check": "A[1,1]*cof(A,1,1) - A[1,2]*cof(A,1,2) + A[1,3]*cof(A,1,3) == det(A)"}
    「P⁻¹AP = D なら Aⁿ = P⁻¹DⁿP」→ {"setup": ["P = rand_inv(2)", "D = rand_diag(2)", "A = P*D*inv(P)"], "given": ["inv(P)*A*P == D"],
      "check": "A**n == inv(P)*D**n*P"}
    「ᵗ(AB) = ᵗA ᵗB」→ {"setup": ["A = rand(2,3)", "B = rand(3,2)"], "given": [], "check": "T(A*B) == T(A)*T(B)"}
    「A = [[1,2],[3,0]] の A² は [[1,4],[9,0]]」→ {"setup": ["A = [[1,2],[3,0]]"], "given": [], "check": "A**2 == [[1,4],[9,0]]"}
    「|A + B| = |A| + |B|」→ {"setup": ["A = rand(2)", "B = rand(2)"], "given": [], "check": "det(A+B) == det(A)+det(B)"}"""

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"claims": {"type": "array", "items": {"type": "object", "properties": {
        "claim": {"type": "string"}, "lead": {"type": "boolean"},
        "test": {"type": "object", "properties": {
            "setup": {"type": "array", "items": {"type": "string"}},
            "given": {"type": "array", "items": {"type": "string"}},
            "check": {"type": "string"}}, "required": ["setup", "given", "check"]}},
        "required": ["claim", "lead", "test"]}}},
    "required": ["claims"],
}

JUDGE_SYSTEM = """あなたは大学 1 年の線形代数の採点者です。主張の一覧を渡すので、それぞれが数学的に正しいかだけを判定します。
- verdict："true"（いつも正しい）／"false"（誤り。一般には成り立たない・反例がある・記号や向きが違う）／
  "depends"（主張に書かれていない条件しだいで正しくも誤りにもなる）。
- reason：判定の理由を 1〜2 文（正しい形・反例の考え方・必要な条件）。数の例は書かなくてよい。
記号は教科書の書き方（下の用語表）で読む。教科書の抜粋があれば、教科書の定義・書き方に合わせて判定する。
最後に JSON {"verdicts": [{"verdict": "...", "reason": "..."}]}（主張と同じ順・同じ個数）だけを書く。

""" + P.GLOSSARY


def enabled() -> bool:
    return os.environ.get("TUTOR_VERDICT", "1") != "0"


def code_mode() -> str:
    """コードの判定の使い方。fallback（既定）：モデルの判定が無いときだけ使う／override：あればモデルの判定の代わりに使う／off。
    銀行 2〜6 のはい・いいえの質問で測ると、中立の主張にしてから考えさせた判定は h056・h096 を含めて誤りが無かった一方、
    コードの判定は、式に書けない主張（「0a は数の 0」「EA と AE の E は同じ」）をモデルが誤った式にしたために誤った
    （reports/tutor_eval/e2_verdict_*）。そのため既定ではモデルの判定を優先する。"""
    v = os.environ.get("TUTOR_VERDICT_CODE", "fallback").strip()
    return v if v in ("fallback", "override", "off") else "fallback"


def effort() -> str:
    return os.environ.get("TUTOR_VERDICT_EFFORT", "low").strip() or "low"


# 学生が自分の考えを言い切って同意を求める形。このときだけ「はい」＝主張が正しい、と決めてよい。
# 「〜は変わる？」のような問いは、取り出しが主張を否定の向き（「変わらない」）に書くことがあり（銀行の e046）、
# 「はい・いいえ」と主張の真偽の対応が決まらない
ASSERT_RE = re.compile(r"よね|でしょ|じゃん|でいい|でOK|って(?:こと|正しい)|合ってる|あってる|だろ")


def assertive(question: str) -> bool:
    return bool(ASSERT_RE.search(question or ""))


def _lead(rows: list[dict]) -> dict | None:
    """最初の文の結論を決める主張。判定が混ざる（前提は正しいが結論は誤り、銀行の h040「積が E になるから逆行列だよね？」）
    ときは決めない（「はい」だけで始めさせない）。"""
    vs = {r.get("verdict") for r in rows if r.get("verdict")}
    if len(vs) > 1:
        return None
    return next((r for r in rows if r.get("lead") and r.get("verdict")), None)


def looks_like(question: str, plan: dict | None = None) -> bool:
    """学生の考えを確かめる問い（はい・いいえの問い）がありそうか。分解（plan）が yesno の問いを挙げていれば、それも使う。"""
    if any(a.get("kind") == "yesno" for a in (plan or {}).get("asks") or []):
        return True
    return bool(BELIEF_RE.search(question or ""))


def extract(llm, question: str) -> list[dict]:
    data = llm.json("verdict_extract", EXTRACT_SYSTEM, f"質問: {question}", schema_name="verdict_extract",
                    schema=EXTRACT_SCHEMA, max_tokens=900) or {}
    out = []
    for c in (data.get("claims") or [])[:2]:
        t = str((c or {}).get("claim") or "").strip()
        if t:
            test = c.get("test") if isinstance(c.get("test"), dict) and str(c["test"].get("check") or "").strip() else None
            out.append({"claim": t[:300], "lead": bool(c.get("lead")), "test": test})
    return out


def judge(llm, claims: list[dict], context: str = "", eff: str | None = None) -> list[dict] | None:
    """モデルの判定（考えさせる）。質問の言い方は渡さず、中立の主張だけを渡す。読めなければ None。"""
    lst = "\n".join(f"{i + 1}. {c['claim']}" for i, c in enumerate(claims))
    user = (f"主張:\n{lst}\n\n" + (f"教科書の抜粋（参考）:\n{context[:5000]}" if context else "（教科書の抜粋なし）"))
    raw = TC.text(llm, "verdict_judge", JUDGE_SYSTEM, user, effort=eff or effort(), max_tokens=12000)
    data = TC.parse_json(raw) if raw.strip() else None
    vs = (data or {}).get("verdicts")
    if not isinstance(vs, list):
        vs = TC.items(raw, "verdict")  # 全体の JSON が壊れていても、判定の項目は読む
    if not isinstance(vs, list) or len(vs) != len(claims):
        return None
    out = []
    for v in vs:
        k = str((v or {}).get("verdict") or "").strip().lower()
        out.append({"verdict": k if k in KINDS else None, "reason": str((v or {}).get("reason") or "")[:300]})
    return out


def decide(llm, question: str, claims: list[dict], context: str = "", eff: str | None = None,
           mode: str | None = None, falsify_only: bool = False) -> list[dict]:
    """主張ごとの {claim, lead, verdict, reason, by: code/model, model_verdict, code}。判定できなかった主張は verdict=None。
    falsify_only：コードの判定は反例（成り立たない組）が見つかったときだけ使う。乱数の有限回の試行で成り立ったことを「正しい」に
    しない（codex_safety_proposal・codex_cycle_proposal の指摘。聞かれたことだけに答える回答 strict_answer で使う）。"""
    if not claims:
        return []
    mode = mode or code_mode()
    code = (CT.test_claims([c.get("test") for c in claims], question) if mode != "off"
            else [{"result": None}] * len(claims))
    model = judge(llm, claims, context, eff) or [{"verdict": None, "reason": ""}] * len(claims)
    out = []
    for c, m, r in zip(claims, model, code):
        row = {"claim": c["claim"], "lead": c.get("lead", False), "assertive": assertive(question),
               "model_verdict": m["verdict"], "reason": m["reason"],
               "code": {k: r.get(k) for k in ("result", "trials", "why", "counter") if k in r}, "test": c.get("test")}
        usable = r.get("result") is False if falsify_only else r.get("result") is not None
        if r.get("result") is False and r.get("counter") and m["verdict"] == "false":
            # モデルも「いいえ」で、コードが反例の組を見つけた：コードの判定として画面に反例を出す（理由はモデルの文を使わない）。
            # LMS の確認：「det(A+B)=det A+det B でいいよね？」で、反例が見つかっていたのに画面に出ず、教科書が見つからないと
            # 「いいえ」も言わずに終わった
            row.update(verdict="false", by="code", counter=r["counter"],
                       reason="具体的な行列で確かめると、成り立たない組がある。")
        elif usable and (mode == "override" or not m["verdict"]):
            # コードの判定を使う（乱数の行列で確かめた）。モデルの理由が逆の結論なら、理由は使わない
            row["verdict"] = "true" if r["result"] else "false"
            row["by"] = "code"
            if m["verdict"] != row["verdict"]:
                row["reason"] = ("具体的な行列（乱数）で確かめると、" + ("すべての組で成り立つ。" if r["result"] else "成り立たない組がある。"))
        else:
            row["verdict"] = m["verdict"]
            row["by"] = "model" if m["verdict"] else None
        out.append(row)
    return out


def prompt_block(rows: list[dict]) -> str:
    """説明を書く呼び出しに渡す判定（結論はこれに従わせる）。"""
    rows = [r for r in rows if r.get("verdict")]
    if not rows:
        return ""
    lines = ["学生の考え（はい・いいえの問い）は、システムが別に確かめた。結論は必ずこの判定に従う（判定と食い違うことを書かない。"
             "学生の言い方に合わせて肯定しない）："]
    for r in rows:
        how = "（コードで確かめた）" if r.get("by") == "code" else ""
        line = f"- 主張「{r['claim']}」は{KIND_JA[r['verdict']]}{how}。理由：{r.get('reason') or '（なし）'}"
        if r.get("assertive", True) and r["verdict"] in ("true", "false"):
            line += " → 学生のこの考えには " + ("「はい」" if r["verdict"] == "true" else "「いいえ」") + " と答える。"
        elif r["verdict"] == "depends":
            line += " → 「場合による」と答え、どんな条件のとき正しいかを言う。"
        else:
            line += " → 結論はこの判定に合わせる（「はい・いいえ」は学生の問いの言い方に合わせて選ぶ）。"
        lines.append(line)
    lead = _lead(rows)
    if lead and lead.get("assertive", True):
        first = {"true": "「はい」", "false": "「いいえ」", "depends": "「条件による」"}[lead["verdict"]]
        lines.append(f"回答の最初の文は {first} で始め、正しい形（または条件）を一言で言う。")
    elif len({r["verdict"] for r in rows}) > 1:
        lines.append("正しい部分と誤っている部分があるので、最初の文で「はい」だけ・「いいえ」だけで始めず、どこが正しくどこが誤りかを言い分ける。")
    else:
        lines.append("回答の最初の文で、この判定どおりの結論を言う。")
    return "\n".join(lines)


_YES = re.compile(r"^(?:はい|そうです|その通り|そのとおり|正しいです|合っています|あっています|成り立ちます|同じです|同じもの|使えます|できます|"
                  r"いいです|よいです|大丈夫です|OK)")
_NO = re.compile(r"^(?:いいえ|違います|ちがいます|正しくありません|誤り|間違い|成り立ちません|成り立たない|同じではありません|"
                 r"使えません|できません|言えません|なりません|いけません|そうではありません|そうとは限りません|限りません)")


def first_sentence(text: str) -> str:
    for line in (text or "").split("\n"):
        s = re.sub(r"^[\s>*#\-・]+|\*\*", "", line).strip()
        if s and not s.startswith(("$$", "[[fig:", "[[quote:")):  # 引用の印（strict_answer）は文ではない
            return re.split(r"(?<=[。！？])", s)[0]
    return ""


def stance(text: str) -> str | None:
    """回答の最初の文が「はい」側か「いいえ」側か（分からなければ None）。"""
    s = first_sentence(text)
    if _NO.match(s):
        return "false"
    if _YES.match(s):
        return "true"
    return None


def contradicts(text: str, rows: list[dict]) -> bool:
    """最初の問いの判定と、回答の最初の文の「はい・いいえ」が逆か（条件による判定は確かめない）。"""
    lead = _lead(rows)
    if not lead or lead.get("verdict") not in ("true", "false") or not lead.get("assertive", True):
        return False
    st = stance(text)
    return st is not None and st != lead["verdict"]


def fix_instruction(rows: list[dict]) -> str:
    lead = _lead(rows)
    ans = "「いいえ」" if lead["verdict"] == "false" else "「はい」"
    return (f"前の下書きは最初の文の結論が判定と逆だった。主張「{lead['claim']}」は{KIND_JA[lead['verdict']]}"
            f"（理由：{lead.get('reason') or 'なし'}）。最初の文を {ans} で始め、本文全体をこの判定に合わせて書き直す。")


def force_first(text: str, rows: list[dict]) -> str:
    """書き直しても最初の文が逆のとき：その文を、判定どおりの定型の文に差し替える（逆の結論を画面に出さない）。"""
    lead = _lead(rows)
    s = first_sentence(text)
    head = ("いいえ、その考えは正しくありません。" if lead["verdict"] == "false" else "はい、その考えで正しいです。")
    if s and s in text:
        return text.replace(s, head, 1)
    return head + "\n\n" + text
