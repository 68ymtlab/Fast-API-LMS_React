"""説明を書いたあとに、別の考えさせる呼び出し（Flash-Next、考える量は TUTOR_VERIFY_EFFORT）で、数学的に誤った主張を挙げさせる。

なぜ：説明を書く呼び出しを考えさせても、重大な誤りは 0 にならなかった（考える量 low / medium / xhigh で 39 問中 8 / 4 / 8、
effort_*）。誤りの多くは向き・符号・位置の取り違え、言い過ぎ、学生の誤解の肯定で、書く呼び出しは自分の書いた文を
見直していない。書いたものを別の呼び出しで読ませる。考えさせない照合（ground.py）は既知の誤り 42 件中 8 件だった。

挙げられたら、1 文だけを直さず、回答全体を指摘つきで書き直させる（1 文だけの直しは前後と矛盾した：h056 の ground の直し）。
書き直したものをもう一度確かめ、まだ挙げられた文は消す（誤った文を出すより、出さないほうがよい）。
書き直したあとの確かめには前の指摘を渡し、直ったかも確かめさせる（_prior_block）。
TUTOR_VERIFY=0 で止める。TUTOR_VERIFY_PASSES（既定 base,base：一般の確かめを独立に 2 回）、TUTOR_VERIFY_CONFIRM（既定 0）。
"""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor

from llm_errors import LLMDownAbort, is_llm_unavailable

from . import ground as GR
from . import prompts_v2 as P
from . import thinkcall as TC

SYSTEM = """あなたは大学 1 年の線形代数の採点者です。学生の質問、教科書の抜粋（チューターに根拠として渡したもの）、
システム（コード）が計算した結果（正しい）、チューターの回答の下書きを渡します。下書きから、数学的に誤っている主張を探します。

探すもの：
- 定義・定理・条件の誤り（必要条件と十分条件の取り違え、例外の見落とし、「必ず」「どんな〜でも」の言い過ぎ・過度の一般化）
- 向き・符号・順序・位置の取り違え（行と列、左と右、転置する側、積の順、回転の向き、余因子の符号、P と P⁻¹ の位置）
- 学生の誤った考えを肯定している（「はい」と言って本文は逆を書く、などの自己矛盾を含む）
- この問題について計算せずに言い切った値・性質で、システムの計算結果や自分で確かめた計算と食い違うもの
- 教科書の抜粋・用語表と食い違う定義・記号・用語の使い方
挙げないもの：言い方が少し雑なだけ・説明が足りないだけ・教科書に書いていないが正しいこと・書き方の好み。確かに誤りと言えるものだけを挙げる。
主張が正しいか迷ったら、小さな行列やベクトルで自分で計算して確かめる。「この問題の計算」などシステムが計算した部分は正しいものとして扱う。
quote は下書きからそのまま写した引用（1 文の中の 15〜80 字）、why は何がどう誤りで正しくは何か（1〜2 文）。
最後に JSON {"errors": [{"quote": "...", "why": "..."}]} だけを書く（誤りが無ければ {"errors": []}）。

""" + P.GLOSSARY

MAX_FLAGS = 4
# 既定は一般の確かめを独立に 2 回（同時に動かし、指摘を合わせる）。F2 の測定（f2_verify_out.jsonl、f2_score.py）：
# 既知の重大な誤り 89 件（68 回答）と、監査で誤りなしの 100 回答で、
#   low 1 回（いままで）  62%・誤りなしで何か挙げた 3%
#   low 2 回の和        72%・4%   ← 既定
#   medium 1 回         62%・3%（考える量を上げても見つける数は増えない）
#   focus（一覧）との和  74%・8%（誤りなしで挙げすぎ。一覧を作った 7 つ目以外の誤り 78 件では low 2 回の和と同じ 61 件）
#   指摘の確かめ（confirm）を足すと 70%・3%（見つける数が減り、時間が増える）
# 誤りなしで挙げる率は 5% 以下に抑える決まり。時間は 1 回の確かめの中央値 21 秒 → 2 回同時で 26 秒（p90 43 → 49 秒）。
DEFAULT_PASSES = "base,base"
DEFAULT_CONFIRM = "0"

# 取り違えに絞った確かめ（TUTOR_VERIFY_PASSES に focus を含めると動く。既定では使わない：上の測定で誤りなしの回答に挙げすぎた）。7 つ目の 300 問の本文の重大 7 件は、
# 1 回目の確かめを通った（hold7_final の verify_claims）。種類は、行と列（i215、6 つ目の h058 でも同じ）、添字の役割（i182）、
# 公式の手順の抜け（i137）、1 次関係式の係数（i249）、言い過ぎ（i165）、下に付く例についての主張（i074）、符号の理由（i275）。
# 一般の確かめは「全体」を読むので、こうした位置・役割の細部を記号の位置まで照らしていなかった。一覧の項目ごとに、
# 該当する文だけを抜き出して小さな例で確かめさせる。
FOCUS_SYSTEM = """あなたは大学 1 年の線形代数の採点者です。チューターの回答の下書きを、取り違えの起きやすい点に絞って確かめます。
下の一覧の項目ごとに、下書きの中でその項目に当たる文を探し、教科書の抜粋の定義・式と、記号の位置・添字・順序まで照らし合わせ、
小さな具体例（2 次や 3 次の行列、成分を文字で置いた行列）で実際に確かめる。当たる文が無い項目は飛ばす。
1. 行と列：行の和と列の和、行で展開と列で展開、行ベクトルとして並べるか列ベクトルとして並べるか、行の変形と列の変形のどちらの話か。
   たとえば、すべての行を 1 つの行に足したとき、その行の各成分は各列の和になる。
2. 添字の役割：a_{ij} の i と j のどちらが何番目のベクトル・何番目の成分か（抜粋でのベクトルの書き方と照らす）、行番号と列番号、和の添字。
3. 掛ける向き：左から掛けるか右から掛けるか、積の順、P と P^{-1} の位置、基本行列を左右どちらから掛けると行・列どちらの変形か。
4. 転置：どちらを転置するか、積の転置の順。
5. 余因子：符号 (-1)^{i+j}、どの行と列を除くか、余因子行列で ã_{ij} を置く位置。
6. 区分けした行列（ブロック）の位置と積。
7. 公式・手順の書き方：手順の抜け（成分の入れ替え・符号の反転・割る など）、手順の順序の入れ替え、移項したときの係数（a_i = Σ c_j a_j を移項した係数は 1 と -c_j）。
8. 言い過ぎ：「〜なら必ず」「〜でなければ〜でない」「どんな〜でも」が、小さな反例で崩れないか。
9. 下に付く計算・例について言ったこと（「下の例で〜が分かる」「下の計算のとおり〜」）：渡したシステムの計算・例の実際の数・行列と合っているか
   （例で計算していない量、例が示していない性質を言っていないか）。
10. 符号・大小・場合分けの理由：式の符号や条件の違いを説明する理由が、実際の式変形と合っているか。
確かに誤りと言えるものだけを挙げる。言い方が少し雑なだけ・説明が足りないだけ・正しい言い換え・書き方の好みは挙げない。
「この問題の計算」などシステムが計算した部分は正しいものとして扱う。
quote は下書きからそのまま写した引用（1 文の中の 15〜80 字）、why は何がどう誤りで正しくは何か（1〜2 文）。
最後に JSON {"errors": [{"quote": "...", "why": "..."}]} だけを書く（誤りが無ければ {"errors": []}）。

""" + P.GLOSSARY

# 指摘そのものを確かめる（TUTOR_VERIFY_CONFIRM=1 で動く。既定では使わない：i182 の誤った指摘を 3 回中 1 回しか退けず、
# 全体では見つける数が 72% → 70% に減った）。確かめの指摘が誤っていると、正しい文を誤った形に書き直させる：
# 7 つ目の i182 は、正しく書いた「j がベクトルの番号」を確かめが誤りとし（抜粋と逆の書き方を「定理の書き方」とした）、
# 書き直しが逆の誤りになった。書き直す前に、指摘ごとに抜粋・小さな例と照らして、本当に誤りかを別の呼び出しで確かめる。
CONFIRM_SYSTEM = """あなたは大学 1 年の線形代数の採点者です。別の採点者が、チューターの回答の下書きの中の文を「数学的に誤り」と指摘しました。
指摘ごとに、指摘が正しいか（下書きのその文が本当に誤りか）を確かめます。教科書の抜粋の定義・記号の書き方と照らし、小さな具体例で実際に計算する。
指摘の理由が抜粋と食い違う、引用の文は正しい、言い方の問題だけ、のどれかなら、その指摘は誤り（error を false）。
確かに誤りなら error を true。迷ったら、小さな例で計算した結果に従う。
最後に JSON {"checks": [{"n": 指摘の番号, "error": true または false, "why": "1 文"}]} だけを書く。

""" + P.GLOSSARY

FIX_HEAD = ("前の下書きを確かめたところ、次の主張が数学的に誤りだった。回答全体を書き直す。指摘された主張は書かず、正しい形にする。"
            "指摘と同じ誤りを含む前後の文・最初の文の結論・まとめも、正しい内容に合わせて直す（一部だけ直して前後と矛盾させない）。"
            "正しい形に自信が無い主張は書かない：")


def passes() -> list[str]:
    """確かめの呼び出しの並び（TUTOR_VERIFY_PASSES、カンマ区切り）。base = 一般の確かめ、focus = 取り違えの一覧に絞った確かめ。
    同じ名前を 2 つ並べると独立に 2 回。複数あれば同時に動かし、指摘を合わせる。"""
    raw = os.environ.get("TUTOR_VERIFY_PASSES", DEFAULT_PASSES)
    out = [p.strip() for p in raw.split(",") if p.strip() in ("base", "focus")]
    return out or ["base"]


def confirm_enabled() -> bool:
    return os.environ.get("TUTOR_VERIFY_CONFIRM", DEFAULT_CONFIRM) != "0"


def enabled() -> bool:
    return os.environ.get("TUTOR_VERIFY", "1") != "0"


def effort() -> str:
    return os.environ.get("TUTOR_VERIFY_EFFORT", "low").strip() or "low"


def user_text(question: str, context: str, facts: str, draft: str, prior: list[dict] | None = None) -> str:
    return (_prior_block(prior) + f"質問: {question}\n\n教科書の抜粋:\n{(context or '（なし。教科書に答えが見つからなかった）')[:6000]}\n\n"
            + (f"システムが計算した結果と、回答の最後にシステムが付ける計算・例（数はコードが計算。正しい）:\n{facts[:4000]}\n\n"
               if facts.strip() else "")
            + f"回答の下書き:\n{draft}")


def _prior_block(prior: list[dict] | None) -> str:
    """書き直したあとの確かめに、前の下書きへの指摘を渡す。7 つ目の 300 問で、書き直した 45 回答のうち 5 回答に本文の重大が
    残った（書き直さなかった 205 回答では 4）。i137 は「a と d の入れ替えが抜けている」と挙げたのに、書き直しも同じ手順の抜けを
    書き、2 回目の確かめは何も挙げなかった。指摘が直っているかを、2 回目の確かめに確かめさせる。
    測定（f2_recheck_out.jsonl：書き直した回答のうち本文の重大 5・誤りなし 17）：指摘を渡さない 1/5・誤りなしで挙げた 1/17、
    渡す 3/5（i137・i215・i249）・1/17（同じ回答）。"""
    if not prior:
        return ""
    return ("前の下書きへの指摘（この回答はそれを受けて書き直したもの。指摘された誤りが直っているか、書き直しで別の誤りが"
            "入っていないかも確かめる。直っていなければ、その文を挙げる）:\n"
            + "\n".join(f"- 「{f['quote']}」：{f['why']}" for f in prior) + "\n\n")


def check(llm, question: str, context: str, facts: str, draft: str, eff: str | None = None,
          prior: list[dict] | None = None) -> list[dict] | None:
    """[{quote, why}]（誤りが無ければ []）。読めなかったら None（確かめられなかった）。"""
    raw = TC.text(llm, "verify_claims", SYSTEM, user_text(question, context, facts, draft, prior), effort=eff or effort(),
                  max_tokens=16000)
    return parse(raw)


def check_focus(llm, question: str, context: str, facts: str, draft: str, eff: str | None = None,
                prior: list[dict] | None = None) -> list[dict] | None:
    """取り違えの一覧に絞った確かめ。戻り値は check と同じ。"""
    raw = TC.text(llm, "verify_focus", FOCUS_SYSTEM, user_text(question, context, facts, draft, prior), effort=eff or effort(),
                  max_tokens=16000)
    return parse(raw)


def check_all(llm, question: str, context: str, facts: str, draft: str,
              prior: list[dict] | None = None) -> tuple[list[dict] | None, dict]:
    """passes() の確かめを同時に動かして指摘を合わせ、confirm_enabled() なら指摘そのものを確かめる。
    戻り値は（指摘、記録）。どの確かめも読めなかったら指摘は None。"""
    names = passes()
    fns = {"base": check, "focus": check_focus}
    info: dict = {"passes": names}
    if len(names) == 1:
        got = [fns[names[0]](llm, question, context, facts, draft, prior=prior)]
    else:
        with ThreadPoolExecutor(len(names)) as ex:
            futs = [ex.submit(fns[n], llm, question, context, facts, draft, None, prior) for n in names]
            got = []
            for f in futs:
                try:
                    got.append(f.result())
                except LLMDownAbort:
                    raise
                except Exception as exc:  # noqa: BLE001 - 1 つの確かめが失敗しても、ほかの指摘は使う
                    if is_llm_unavailable(exc):
                        raise
                    info.setdefault("errors", []).append(f"{type(exc).__name__}: {exc}"[:160])
                    got.append(None)
        info["each"] = got
    flags = merge(*got)
    if flags and confirm_enabled():
        kept = confirm(llm, question, context, facts, draft, flags)
        if kept is not None:
            info["rejected"] = [f for f in flags if f not in kept]
            flags = kept
    return flags, info


def confirm(llm, question: str, context: str, facts: str, draft: str, flags: list[dict],
            eff: str | None = None) -> list[dict] | None:
    """指摘のうち、確かめても誤りとされたものだけを返す。読めなかったら None（呼ぶ側は指摘をそのまま使う）。"""
    if not flags:
        return []
    lst = "\n".join(f"{i + 1}. 引用「{f['quote']}」 指摘の理由：{f['why']}" for i, f in enumerate(flags))
    raw = TC.text(llm, "verify_confirm", CONFIRM_SYSTEM, user_text(question, context, facts, draft) + "\n\n指摘:\n" + lst,
                  effort=eff or effort(), max_tokens=16000)
    data = TC.parse_json(raw) if (raw or "").strip() else None
    rows = data.get("checks") if isinstance(data, dict) and isinstance(data.get("checks"), list) else TC.items(raw, "error")
    if not rows:
        return None
    rejected = set()
    for r in rows:
        try:
            n = int(r.get("n"))
        except (TypeError, ValueError):
            continue
        if r.get("error") is False or str(r.get("error")).lower() == "false":
            rejected.add(n)
    return [f for i, f in enumerate(flags) if i + 1 not in rejected]


def merge(*lists: list[dict] | None) -> list[dict] | None:
    """いくつかの確かめの指摘をまとめる（同じ文への指摘は 1 つ）。すべて読めなかったときだけ None。"""
    if all(x is None for x in lists):
        return None
    out: list[dict] = []
    for x in lists:
        for f in x or []:
            if not any(_same(f["quote"], g["quote"]) for g in out):
                out.append(f)
    return out[:MAX_FLAGS]


def _norm(s: str) -> str:
    return re.sub(r"[\s$\\{}()（）「」、。,.]", "", s or "")


def _same(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    k = min(8, max(4, min(len(a), len(b)) // 2))
    return any(a[i:i + k] in b for i in range(len(a) - k + 1))


def parse(raw: str) -> list[dict] | None:
    data = TC.parse_json(raw) if (raw or "").strip() else None
    if data is not None and isinstance(data.get("errors"), list):
        errs = data["errors"]
    else:
        # 全体の JSON が壊れていても、quote を持つ項目は読む（無ければ確かめられなかった）
        errs = TC.items(raw, "quote")
        if not errs and not re.search(r"\"errors\"\s*:\s*\[\s*\]", raw or ""):
            return None
    out = []
    for e in errs:
        if isinstance(e, dict) and str(e.get("quote") or "").strip():
            out.append({"quote": str(e["quote"])[:200], "why": str(e.get("why") or "")[:300]})
    return out[:MAX_FLAGS]


def fix_instruction(flags: list[dict]) -> str:
    return FIX_HEAD + "\n" + "\n".join(f"- 「{f['quote']}」：{f['why']}" for f in flags)


def remove_flagged(text: str, flags: list[dict]) -> tuple[str, list[str]]:
    """挙げられた主張を含む文を消す（見つからない引用は消さない）。段落が空になれば段落ごと消す。"""
    removed = []
    for f in flags:
        sent = GR.locate(text, f["quote"])
        if not sent or sent not in text:
            continue
        text = text.replace(sent, "", 1)
        removed.append(sent[:200])
    if removed:
        paras = [p for p in re.split(r"\n\s*\n", text) if re.sub(r"[\s*]", "", p)]
        keep = []
        for i, p in enumerate(paras):
            # 中身が消えて見出し（**…** だけの段落）だけが残ったら、見出しも消す
            nxt = paras[i + 1] if i + 1 < len(paras) else None
            if _HEAD.match(p.strip()) and (nxt is None or _HEAD.match(nxt.strip())):
                continue
            keep.append(p.rstrip())
        text = "\n\n".join(keep)
    return text.strip(), removed


_HEAD = re.compile(r"^\*\*[^*\n]+\*\*$")
