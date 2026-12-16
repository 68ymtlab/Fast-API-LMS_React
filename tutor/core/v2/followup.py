"""会話の続きの質問（「もっと簡単に言って」「じゃあ固有ベクトルは？」「なんで？具体例で」）を、前のやりとりから
1 つで読める質問に書き直す。

LMS の画面の確認（reports/tutor_eval/debug2_qs.json の h1〜h3）：qa の流れは毎回送られた文だけで答えていたので、
「固有値ってなに？」のあとの「もっと簡単に言って」を「この概念を最も簡潔に定義すると何か」と分けて教科書に無いとし、
中身の無い文を返した。書き直すのは、会話の途中で、短く、前を指す言葉がある発言だけ（ほかの質問は今までどおり）。

2026-12-17：会話の評価（reports/tutor_eval/multiturn、35 会話・152 ターン）で、2 ターン目以降 117 ターン中 52 ターンで
流れが切れた。「(2,2)だけもう一回」「逆行列をどちらから掛けるかだけ教えてください」のように、短くないか前を指す言葉が無い
発言は書き直されず、答えの段は前の問題を知らないまま答えた（質問の数だけで別の行列を作った、など）。
そこで、会話の途中の発言は毎回書き直しにかける（TUTOR_FOLLOWUP=short で前の決め方に戻せる）。新しい問題・一般的な質問は
モデルがそのまま返す。書き直しが学生の数を落とすか、会話に無い数を足したら、書き直しは使わない（check）。
"""
from __future__ import annotations

import os
import re
import unicodedata

MAX_LEN = 40  # これより長い発言は、それだけで読める質問として扱う
_MARK = re.compile(
    r"^(?:じゃあ|じゃ|では|それ|これ|その|この|あと|もっと|さらに|なんで|なぜ|どうして|例|具体例|さっき|今の|いまの|上の|前の|"
    r"同じ|逆に|ほかに|他に|続き|つまり|ということは|え[、？?]?)"
    r"|(?:それ|これ|その|この|さっき|上の|今の|いまの|前の|同じ)(?:行列|ベクトル|式|答え|問題|例|方法|やり方|計算|固有値|場合|とき)?(?:は|って|の|を|で|が)"
    r"|もっと|具体例|例を|例で|簡単に|わかりやすく|分かりやすく|詳しく|言い換え")

SYSTEM = (
    "あなたは線形代数のチューターの前処理係です。学生の最新の発言は、前のやりとりの続きかもしれません。"
    "前のやりとりを読まなくても同じ意味になる 1 つの質問に書き直してください。\n"
    "- 発言がそれだけで意味の通る質問なら（問題の数がすべて書いてある、前と関係のない新しい問題、"
    "「そもそも〇〇って何？」のような一般的な質問）、発言をそのまま返す。\n"
    "- 前の問題の続きなら、その問題の行列・ベクトル・連立方程式・点・変換の条件を、前のやりとりに書かれた成分のまま書き込む。"
    "何を求めるのか（どの成分か、どちらの積か、何を使うのか）もはっきり書く。"
    "指示語（それ・この行列・さっきの など）や省かれた話題も、具体的な用語・行列・数に置きかえる。\n"
    "- 会話の中で同じ名前（A など）が決め直されていたら、いちばん新しいものを使う。"
    "学生が「最初の A」のようにはっきり指していれば、それを使う。\n"
    "- 書き直した質問の中では、1 つの名前（A・B など）を 1 つの行列にだけ使う。前の問題の行列と今の行列で名前が重なるときは、"
    "「最初の B = （成分）」「新しい A = （成分）」のように呼び分ける。\n"
    "- 「じゃあ〜なら？」「〜だったら？」のように条件だけを変えた発言は、前と同じものを求める質問にする"
    "（前に逆行列を求めていたなら、新しい条件での逆行列を求める）。\n"
    "- チューターが前に出した結果を使う質問（「その逆行列で」「さっきの BA の行列式」）では、それが何の結果か"
    "（例：前の問題の行列 A = （成分） の逆行列）を書く。チューターの答えに書かれた値（結果の行列・数・一般解）は写さない。"
    "システムがもう一度計算するので、何の結果かを書けばよい。\n"
    "- 学生が自分について言ったこと（わかったところ、勘違い、自分の答えや計算）は落とさずに残す。"
    "自分の考えや思い込みを言っただけの発言でも、前の問題の続きなら、その問題の式や行列を書き込む。"
    "学生の発言にある数・式は、すべて残す。\n"
    "- 学生が聞きたいこと・頼んでいること（もっと簡単に、例を出して、理由を知りたい、そこだけ など）はそのまま残す。答えは書かない。\n"
    "- 前のやりとりの最後に「確かめの問題」があり、学生の発言がその答え（「5 で合ってる？」「正則だと思うけど正しい？」など）なら、"
    "確かめの問題の文を書き込んで、その答えを聞く質問にする。前の問題の行列についての問いにしない。\n"
    "- 前のやりとりに無い内容・数は足さない。学生の言い方の意味が決めきれないところは、別の言葉に読みかえず、学生の言葉のまま残す。\n"
    "- 学生の口調（です・ます／くだけた言い方）のまま、1 文から 3 文で。\n"
    'JSON だけを返す：{"standalone": "書き直した質問"}'
)
SCHEMA = {"type": "object", "properties": {"standalone": {"type": "string"}}, "required": ["standalone"],
          "additionalProperties": False}


def enabled() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") != "0"


def _short_only() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") == "short"


def needs(text: str, history: list[dict] | None, short_only: bool = False) -> bool:
    """書き直しにかけるか。前のやりとりがある発言はすべて（TUTOR_FOLLOWUP=short か short_only なら、短く前を指す言葉がある
    発言だけ。turn は確かめの問題を出して答えを待っているあいだ short_only にする：書き直しは確かめの問題を知らない）。"""
    if not history or not any(h.get("role") == "user" for h in history):
        return False
    t = (text or "").strip()
    if short_only or _short_only():
        return 0 < len(t) <= MAX_LEN and bool(_MARK.search(t))
    return len(t) > 0


TURNS = 6  # 書き直しに見せる往復の数（turn.HISTORY_KEEP = 12 件 = 6 往復）


def _history_text(history: list[dict], turns: int = TURNS) -> str:
    rows = [h for h in history if h.get("role") in ("user", "assistant")][-2 * turns:]
    out = []
    for h in rows:
        who = "学生" if h["role"] == "user" else "チューター"
        body = re.sub(r"\s+", " ", str(h.get("text") or "")).strip()
        asked = re.sub(r"\s+", " ", str(h.get("asked") or "")).strip()
        if asked and asked != body:
            body = f"{body}（＝{asked}）"  # 前に書き直した質問。前の問題の数がここに書いてある
        if body:
            out.append(f"{who}: {body}")
    return "\n".join(out)


def _student_side(history: list[dict], turns: int = TURNS) -> str:
    """前のやりとりのうち学生の側（学生の発言と、前に書き直して確かめを通した質問）。チューターの答えの文は入れない：
    チューターの文の値（確かめていない値、教科書の例の値）を書き直しが写すと、質問に書かれた数として計算の入力になってしまう。"""
    rows = [h for h in history if h.get("role") in ("user", "assistant")][-2 * turns:]
    return "\n".join(str(h.get(k) or "") for h in rows if h.get("role") == "user" for k in ("text", "asked"))


_MINUS = str.maketrans({"−": "-", "‐": "-", "‑": "-", "–": "-", "—": "-"})
_TEX_MAT = re.compile(r"\\begin\{[pbvB]?matrix\}(.*?)\\end\{[pbvB]?matrix\}", re.DOTALL)
_TEX_FRAC = re.compile(r"\\d?frac\{([^{}]*)\}\{([^{}]*)\}")


def _tex_mat(m: re.Match) -> str:
    rows = [r for r in re.split(r"\\\\", m.group(1)) if r.strip()]
    return "[" + ",".join("[" + ",".join(c.strip() for c in r.split("&")) + "]" for r in rows) + "]"


def _norm(text: str) -> str:
    """比べるための形：NFKC（全角・上付きの数字）、負の号を -、LaTeX の行列を [[…]]、\\frac を a/b、空白を取る。"""
    t = unicodedata.normalize("NFKC", text or "").translate(_MINUS)
    t = _TEX_FRAC.sub(r"\1/\2", t)
    t = _TEX_MAT.sub(_tex_mat, t)
    return re.sub(r"\s+", "", t)


_NUM = re.compile(r"(?<![\d.])-?\d+(?:\.\d+)?")
_MAT = re.compile(r"\[\[[^\[\]]*\](?:,\[[^\[\]]*\])*\]")
_ROW = re.compile(r"\[([^\[\]]*)\]")
_TUPLE = re.compile(r"\((-?\d+(?:\.\d+)?(?:/\d+)?(?:,-?\d+(?:\.\d+)?(?:/\d+)?)+)\)")
_EQ = re.compile(r"(?<![0-9A-Za-z.+\-_])((?:[-+]?\d*(?:\.\d+)?[a-z](?:_?\d)?){1,8})=(-?\d+(?:\.\d+)?)(?![\d.a-zA-Z])")


_INV = re.compile(r"(?<=[A-Z)\]])\^?\{?-1\}?(?![\d.])")  # 逆行列の -1（A⁻¹ は NFKC で A-1、A^{-1}）。数ではない


def _nums(nt: str) -> list[str]:
    """_norm した文の、符号付きの数（−2 と 2 は別の数）。逆行列の −1 は数えない。"""
    return _NUM.findall(_INV.sub("", nt))


def _numbers(text: str) -> list[str]:
    return _nums(_norm(text))


def check(text: str, q: str, history: list[dict], check_q: str = "") -> str:
    """書き直しを使ってよいか。だめなら理由（空なら使ってよい）。
    書き直しの文はそのまま質問になり、計算の入力が「質問にある数か」の確かめはこの文と照らす。なので、書き直しの数・行列・点・式は
    学生が書いたもの（今の発言か、前の学生の発言）と同じでなければならない（数の集まりだけ比べると、符号の入れかえ・行列の
    並べかえ・転置が通る：r17 の指摘）。学生の発言の数は、すべて書き直しに残る。"""
    said = _norm(text)
    # 確かめの問題の文はコードが計算から作ったもの（確かめた値）なので、学生の側と同じに扱う
    side = _norm(_student_side(history)) + "\n" + _norm(check_q) + "\n" + said
    got = _numbers(q)
    lost = [n for n in dict.fromkeys(_numbers(text)) if n not in got]
    if lost:
        return f"lost_numbers:{lost[:5]}"
    seen = set(_nums(side))
    new = [n for n in dict.fromkeys(got) if n not in seen]
    if new:
        return f"new_numbers:{new[:5]}"
    nq = _norm(q)
    side_mats = _MAT.findall(side)
    for m in _MAT.findall(nq):
        if m in side or _edited(m, side_mats, said):
            continue
        return f"matrix_not_from_student:{m[:60]}"
    # 名前と行列の結びつき：学生が A と呼んだ行列を、書き直しが B と書いていないか（r18：A と B の中身の入れかえが通った）
    bound: dict[str, set[str]] = {}
    for name, m in _NAMED.findall(side):
        bound.setdefault(m, set()).add(name)
    for name, m in _NAMED.findall(nq):
        if m in bound and name not in bound[m]:
            return f"name_swapped:{name}"
    for t in _TUPLE.findall(nq):
        if "(" + t + ")" not in side:
            return f"tuple_not_from_student:{t[:40]}"
    side_eqs = _EQ.findall(side)
    said_nums = set(_nums(said))
    for lhs, rhs in _EQ.findall(nq):
        if (lhs, rhs) in side_eqs:
            continue
        # 右辺だけを学生が今の発言で変えた式（「右辺の7を8にしたら」）
        if any(lhs == l2 for l2, _ in side_eqs) and rhs in said_nums:
            continue
        return f"equation_not_from_student:{lhs}={rhs}"
    # 行列の累乗（A² は NFKC で A2）。−1（逆行列）は数を足さないので見ない。学生が書いた累乗か、今の発言の数（「2回移したら」）
    side_pows = {(n, e.strip("{}")) for n, e in _POW.findall(side)}
    for name, e in _POW.findall(nq):
        e = e.strip("{}")
        if e != "-1" and (name, e) not in side_pows and e not in said_nums:
            return f"power_not_from_student:{name}^{e}"
    clash = _name_clash(nq)
    if clash:
        return f"name_clash:{clash}"
    return ""


_POW = re.compile(r"(?<![A-Za-z])([A-Z])\^?(\{-?\d+\}|-?\d+)(?![\d.,\]])")


def _rows(m: str) -> list[str]:
    return ["[" + r + "]" for r in _ROW.findall(m[1:-1])]


def _edited(m: str, side_mats: list[str], said: str) -> bool:
    """学生が一部の行を書きかえた行列か（「3行目を[3,6,1,5]にしたら」）：学生が書いた行列と同じ形で、違う行はどれも今の発言に
    ある行、ほかの行は同じ位置に同じ行（r18：行の入れかえ・落とし・別の行の書きかえが通った）。"""
    rows = _rows(m)
    for base in side_mats:
        brows = _rows(base)
        if len(brows) != len(rows):
            continue
        diff = [i for i, (a, b) in enumerate(zip(rows, brows, strict=True)) if a != b]
        named = _row_positions(said, len(rows))
        if diff and _CHANGE.search(said) and all(rows[i] in said for i in diff) and (not named or set(diff) <= named):
            return True
    return False


_CHANGE = re.compile(r"に(?:し|変え|かえ|換え|替え|変更|なっ)|だったら|なら|として")
_KANJI = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}


def _row_positions(said: str, n: int) -> set[int]:
    """今の発言が指す行の位置（0 から）。「3行目」「三行目」「一番下の行」「最初の行」。指していなければ空。"""
    out = {int(k) - 1 for k in re.findall(r"(\d)行目", said)}
    out |= {_KANJI[k] - 1 for k in re.findall(r"([一二三四五六])行目", said)}
    if re.search(r"(?:一番下|いちばん下|最後|下)の行(?!列)", said):
        out.add(n - 1)
    if re.search(r"(?:一番上|いちばん上|最初|上)の行(?!列)", said):
        out.add(0)
    return out


_NAMED = re.compile(r"(?<![A-Za-z])([A-Z](?:_\d+|')?)(?::=|=|:|は|\()\(?(\[\[[^\[\]]*\](?:,\[[^\[\]]*\])*\])")
_QUAL = re.compile(r"(最初の|はじめの|初めの|前の|元の|もとの|新しい|今の|別の|次の)[^=\[\]。、,]{0,8}$")


def _name_clash(nq: str) -> str:
    """1 つの名前に違う行列を 2 つ書き、どちらがどれか決まらなければその名前（会話の評価 m023：書き直しが新しい A と
    最初の問題の A を両方「A = …」と書き、答えの段が古い A を使った）。呼び分けの言葉（最初の・新しい …）が
    それぞれ違えば決まる。片方にしか付いていない・同じ言葉なら決まらない。nq は _norm した文。"""
    by_name: dict[str, list[tuple[str, str]]] = {}
    for m in _NAMED.finditer(nq):
        qual = _QUAL.search(nq[max(0, m.start() - 16):m.start()])
        by_name.setdefault(m.group(1), []).append(((qual.group(1) if qual else ""), m.group(2)))
    for name, items in by_name.items():
        if len({body for _, body in items}) < 2:
            continue
        quals: dict[str, str] = {}
        for qual, body in items:
            if not qual or quals.get(qual, body) != body:
                return name
            quals[qual] = body
    return ""


def rewrite(llm, text: str, history: list[dict], info: dict | None = None, check_q: str = "") -> str | None:
    """1 つで読める質問（書き直せない・使えなければ None。info に理由を書く）。check_q は答えを待っている確かめの問題の文
    （画面には答えの下に別の欄で出て、会話の記録には残らない。書き直しが知らないと、確かめの問題への答えを前の問題への問いに
    してしまう：r19）。"""
    hist = _history_text(history)
    if check_q:
        one = re.sub(r"\s+", " ", check_q).strip()
        hist += f"\nチューター（確かめの問題。学生はこれに答えているかもしれない）: {one}"
    user = f"前のやりとり:\n{hist}\n\n学生の最新の発言: {text.strip()}"
    data = llm.json("followup", SYSTEM, user, schema_name="v2_followup", schema=SCHEMA, max_tokens=600)
    q = str((data or {}).get("standalone") or "").strip()
    if not q or len(q) > MAX_OUT:
        if info is not None:
            info["rejected"] = "empty" if not q else "too_long"
        return None
    why = check(text, q, history, check_q)
    if why:
        if info is not None:
            info["rejected"], info["proposed"] = why, q[:MAX_OUT]
        return None
    return q


MAX_OUT = 500  # 3×3 の行列や連立方程式を書き込むと 300 字を超えることがある


_LEAD = re.compile(r"^（「.*?」として答えます）\s*", re.DOTALL)


def strip_lead(text: str) -> str:
    """答えの最初の受け取り方の 1 行を外す（会話の記録に残す答えの本文が、この行で埋まらないように）。"""
    return _LEAD.sub("", text or "", count=1)


def lead_line(question: str) -> str:
    """答えの最初に置く 1 行（どう受け取ったかを学生に見せる）。"""
    return f"（「{question}」として答えます）"
