"""回答の数式（$…$ / $$…$$）の中に書かれた日本語を \\text{…} で囲む。

モデルは「$0x + 0y = (0でない数)$」のように、数式の中に日本語を書くことがある。
KaTeX は数式の中の文字を斜体の数式用の書体で並べるので、日本語が読みにくくなる。
すでに \\text{} などの中にある日本語はそのまま。
"""
from __future__ import annotations

import re

_MATH = re.compile(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", re.S)
_JA = re.compile(r"[ぁ-んァ-ヶーｦ-ﾟ一-龯々〆、。「」（）・]+(?:\s+[ぁ-んァ-ヶーｦ-ﾟ一-龯々〆、。「」（）・]+)*")
_TEXTCMD = re.compile(r"\\(?:text|mathrm|textrm|mbox|textbf|mathbf|operatorname)\s*\{[^{}]*\}")


def _fix(seg: str) -> str:
    keep: list[str] = []

    def hold(m: re.Match) -> str:
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"

    s = _TEXTCMD.sub(hold, seg)
    s = _JA.sub(lambda m: r"\text{" + m.group(0) + "}", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], s)


# ベクトルを \mathbb{a}（黒板太字の小文字）で書いてしまうことがある。教科書の書き方（太字）に直す。\mathbb{R} などの大文字はそのまま
_BB_LOWER = re.compile(r"\\mathbb\s*\{\s*([a-z0-9])\s*\}")  # \mathbb{0}（零ベクトル）も太字に


# \begin{array}{c|c} … 1 & 2 & 1 & 0 \\ … のように、列の指定より実際の列が多いと、数式の表示がエラーになる。
# 列の指定を実際の列の数に合わせる（縦線が 1 本で列が偶数なら、真ん中に縦線：cc|cc）
_ARRAY = re.compile(r"\\begin\{array\}\{([^{}]*)\}(.*?)\\end\{array\}", re.S)


def _fix_array(m: re.Match) -> str:
    spec, body = m.group(1), m.group(2)
    n_spec = len(re.findall(r"[lcr]", spec))
    rows = [r for r in re.split(r"\\\\", body) if r.strip()]
    n_cols = max((r.count("&") + 1 for r in rows), default=n_spec)
    if n_cols <= n_spec:
        return m.group(0)
    if spec.count("|") == 1 and n_cols % 2 == 0:
        new = "c" * (n_cols // 2) + "|" + "c" * (n_cols // 2)
    else:
        new = spec + "c" * (n_cols - n_spec)
    return "\\begin{array}{" + new + "}" + body + "\\end{array}"


def tidy(text: str) -> str:
    if not text or "$" not in text:
        return text
    return _MATH.sub(lambda m: _ARRAY.sub(_fix_array, _BB_LOWER.sub(r"\\boldsymbol{\1}", _fix(m.group(0)))), text)


# ---------------------------------------------------------------------------
# モデルが自分で計算した行列の積を確かめる（比較 6 回目：BA の 2 成分を誤った）
# 「(行列)(行列) = … = (数だけの行列)」の形を見つけ、最後の行列が積と違えば正しい値に置きかえる
# ---------------------------------------------------------------------------

_PMAT = re.compile(r"\\begin\{([pbv]?matrix)\}(.*?)\\end\{\1\}", re.S)


def _num_matrix(body: str):
    from fractions import Fraction
    rows = [r for r in re.split(r"\\\\", body) if r.strip()]
    out = []
    for r in rows:
        row = []
        for c in r.split("&"):
            c = c.strip().replace("−", "-").replace(" ", "")
            m = re.fullmatch(r"(-?)\\[dt]?frac\{(\d+)\}\{(\d+)\}", c)
            try:
                row.append(Fraction(int(m.group(2)), int(m.group(3))) * (-1 if m.group(1) else 1) if m else Fraction(c))
            except (ValueError, ZeroDivisionError):
                return None
        out.append(row)
    return out if out and len({len(r) for r in out}) == 1 else None


def _fmt(x) -> str:
    if x.denominator == 1:
        return str(x.numerator)
    return ("-" if x < 0 else "") + f"\\frac{{{abs(x.numerator)}}}{{{x.denominator}}}"


# 積の名前・行列の前にこれがあれば、その積は左辺の全体（「AB = …」「$AB = …$」）。それ以外（「P^{-1}AP = …」の AP、
# 3 つの行列の積の後ろ 2 つ）は、もっと長い式の一部なので、その部分だけを計算し直して置きかえてはいけない
# （5 つ目の 60 問の再実行 g046：本文の正しい P⁻¹AP = [[0,0],[0,2]] を「AP」の積と読み、[[0,2],[0,2]] に書きかえた。
# この書きかえは数の防火壁の後に動くので、どの網も通らずに画面に出た）
_LHS_START = set("$=,，、:：(（\n")


def _whole_lhs(seg: str, start: int) -> bool:
    """seg[start:] から始まる積が、式の左辺の全体か（直前が式の始まり・「=」・区切りか）。"""
    before = seg[:start].rstrip(" \t")
    if before.endswith(("\\[", "\\(")):
        return True
    return not before or before[-1] in _LHS_START


def fix_products(text: str, log: list | None = None, keep=None) -> str:
    """keep(行列の中身) が真の行列は書きかえない（コードの計算結果・質問の行列と同じ：確かめ済みの値）。"""
    def seg_fix(seg: str) -> str:
        ms = list(_PMAT.finditer(seg))
        repl = {}
        for i in range(len(ms) - 2):
            a, b = ms[i], ms[i + 1]
            if seg[a.end():b.start()].strip(" \\cdot") != "":
                continue  # 2 つの行列が並んでいる（積）ときだけ
            if not _whole_lhs(seg, a.start()):
                continue  # 3 つ以上の積の一部・P^{-1} の後ろなど：この 2 つの積は左辺の全体ではない
            A, B = _num_matrix(a.group(2)), _num_matrix(b.group(2))
            if not A or not B or len(A[0]) != len(B):
                continue
            # 積のあとの「= …」の中で、最初の「数だけの行列」を結果とみなす
            prev = b
            for c in ms[i + 2:]:
                between = seg[prev.end():c.start()]  # 直前の行列との間は「=」だけ（文や別の式があれば、積の結果ではない）
                prev = c
                if between.strip() != "=":
                    break
                C = _num_matrix(c.group(2))
                if C is None:
                    continue
                if keep is not None and keep(c.group(2)):
                    break  # 確かめ済みの行列（コードの結果と同じ）は、読み取りの誤りで書きかえない
                P = [[sum(A[r][k] * B[k][q] for k in range(len(B))) for q in range(len(B[0]))] for r in range(len(A))]
                if len(C) == len(P) and len(C[0]) == len(P[0]) and C != P:
                    kind = c.group(1)
                    repl[c.span()] = f"\\begin{{{kind}}}" + " \\\\ ".join(" & ".join(_fmt(x) for x in row) for row in P) + f"\\end{{{kind}}}"
                    if log is not None:
                        log.append({"wrote": c.group(0), "fixed": repl[c.span()]})
                break
        for (s, e) in sorted(repl, reverse=True):
            seg = seg[:s] + repl[(s, e)] + seg[e:]
        return seg

    if not text or "matrix" not in text:
        return text
    m = _CODE_BLOCK.search(text)  # システムが置いた欄（確かめ済みの計算・教科書の原文）は書きかえない
    head, tail = (text[:m.start()], text[m.start():]) if m else (text, "")
    return _MATH.sub(lambda k: seg_fix(k.group(0)), head) + tail



# ---------------------------------------------------------------------------
# 教科書の用語・記号にそろえる（意味は変わらない置きかえだけ）
# ---------------------------------------------------------------------------

_TERMS = [("ランク", "階数"), ("線形結合", "1次結合"), ("デ・モアブル", "ド・モアブル"), ("ド・モアーブル", "ド・モアブル"), ("手性", "向き")]
_DET_LEFT = re.compile(r"\\(?:det|operatorname\{det\})\s*\\left\(\s*(.*?)\s*\\right\)")
_DET_PAREN = re.compile(r"\\(?:det|operatorname\{det\})\s*\(([^()$]*)\)")
_DET_NAME = re.compile(r"\\(?:det|operatorname\{det\})\s*([A-Z](?:\^\{?-?1\}?|')?)(?![A-Za-z])")
_DET_TEXT = re.compile(r"(?<![A-Za-z\\])det\s*([A-Z])(?![A-Za-z])")


def textbook_terms(text: str) -> str:
    if not text:
        return text
    out = []
    pos = 0
    for m in _MATH.finditer(text):
        out.append(_plain_terms(text[pos:m.start()]))
        seg = m.group(0)
        seg = _DET_LEFT.sub(lambda k: f"\\left|{k.group(1)}\\right|", seg)
        seg = _DET_PAREN.sub(lambda k: f"|{k.group(1)}|", seg)
        seg = _DET_NAME.sub(lambda k: f"|{k.group(1)}|", seg)
        out.append(seg)
        pos = m.end()
    out.append(_plain_terms(text[pos:]))
    return "".join(out)


def _plain_terms(t: str) -> str:
    for a, b in _TERMS:
        t = t.replace(a, b)
    return _DET_TEXT.sub(lambda k: f"|{k.group(1)}|", t)


# ---------------------------------------------------------------------------
# 本文で名前を付けた数の行列について書いた値を確かめる（116 問の監査：BA の成分・|A| の値を誤った）
# 「A = (…)」「B = (…)」と定めたあとの「BA = (…)」「|A| = k」「A^{-1} = (…)」を計算し直し、違えば正しい値に置きかえる。
# 同じ名前を違う行列で 2 回定めていたら、その名前は確かめない（どちらの話か分からない）
# ---------------------------------------------------------------------------

_DEF = re.compile(r"(?<![A-Za-z\\])([A-Z])\s*=\s*\\begin\{([pbv]?matrix)\}(.*?)\\end\{\2\}", re.S)
_PROD_CLAIM = re.compile(r"(?<![A-Za-z\\{])([A-Z])\s*([A-Z])\s*=\s*\\begin\{([pbv]?matrix)\}(.*?)\\end\{\3\}", re.S)
_INV_CLAIM = re.compile(r"(?<![A-Za-z\\{])([A-Z])\^\{?\s*-\s*1\s*\}?\s*=\s*\\begin\{([pbv]?matrix)\}(.*?)\\end\{\2\}", re.S)
_PRODUCT_NEXT = re.compile(r"\s*(?:\\cdot\s*|\\times\s*)?\\begin\{[pbv]?matrix\}")  # 右辺の行列のすぐ後に、もう 1 つ行列が続く
_TIMES_NEXT = re.compile(r"\s*(?:×|\\times|\\cdot|·|\*(?!\*)|\\begin\{|\\left|\|)")  # 右辺の数のすぐ後に、掛け算や行列式が続く
_DET_CLAIM = re.compile(r"\|\s*([A-Z])\s*\|\s*=\s*(-?\s*\d+(?:/\d+)?)(?![\d/.])")


def _mat_md(kind: str, M) -> str:
    return f"\\begin{{{kind}}}" + " \\\\ ".join(" & ".join(_fmt(x) for x in row) for row in M) + f"\\end{{{kind}}}"


def _mul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(len(B))) for j in range(len(B[0]))] for i in range(len(A))]


def _det(M):
    from fractions import Fraction
    n = len(M)
    if n == 1:
        return M[0][0]
    if n == 2:
        return M[0][0] * M[1][1] - M[0][1] * M[1][0]
    return sum((-1) ** j * M[0][j] * _det([r[:j] + r[j + 1:] for r in M[1:]]) for j in range(n)) if n <= 4 else Fraction(0)


def _inv(M):
    from fractions import Fraction
    n = len(M)
    aug = [list(map(Fraction, r)) + [Fraction(int(i == j)) for j in range(n)] for i, r in enumerate(M)]
    for c in range(n):
        p = next((r for r in range(c, n) if aug[r][c] != 0), None)
        if p is None:
            return None
        aug[c], aug[p] = aug[p], aug[c]
        pv = aug[c][c]
        aug[c] = [x / pv for x in aug[c]]
        for r in range(n):
            if r != c and aug[r][c] != 0:
                f = aug[r][c]
                aug[r] = [x - f * y for x, y in zip(aug[r], aug[c])]
    return [row[n:] for row in aug]


# 計算が 2 つ以上のときの見出し「この問題の計算（1）」も含める。含めていなかったので、h113 で 3×3 の Ã の行列式の欄
# 「|A| = −9」を、上の欄の A（2×2）の行列式 1 に書きかえていた（hold6_fnthink ほか 4 回すべて、debug の fixed_products）
# 説明のあとにシステムが置く欄（qa_flow の HEAD_CALC・HEAD_REF・HEAD_FIG、計算の欄の見出し、教科書の原文の引用）も含める。
# 含めていなかったので、教科書の原文の「BA = (0 1 / 1 0)(1 −1 / 1 1) = …」の (0 1 / 1 0) を、上の欄の反例の A・B の積で
# 書きかえ（2026-12-15 の実験問題 4 の確認で 4 回）、「BA を計算したら … 合ってる？」の正しい BA を教科書の例の A・B の積
# (23 34 / 31 46) に書きかえていた（同じ確認の問題 1）。モデルが書いた説明の部分だけを確かめる
_CODE_BLOCK = re.compile(r"\n\n(?:>\s*)?\*\*(?:計算の例|比べてみる|この問題の計算(?:（\d+）)?|計算（説明の根拠）"
                         r"|✓ システムが計算して確かめた結果|あなたの式の計算|教科書の該当箇所|教科書の原文|教科書の例|システムが描いた図)")
_CONDITIONAL = re.compile(r"なら|のとき|とき|場合|もし|ならば|≠|\\neq|でない|ではない|かどうか")


def fix_named(text: str, log: list | None = None, keep=None) -> str:
    """モデルが書いた部分だけを見る。コードが付けた「計算の例」「比べてみる」の行列は名前の定義に使わない
    （「|A| = 0 なら…」の 0 を、計算の例の A の行列式で上書きしていた：新しい 60 問 2 回目の答え直し）。
    keep(行列の中身) が真の行列（確かめ済みの値）は書きかえない。"""
    if not text or "matrix" not in text:
        return text
    m = _CODE_BLOCK.search(text)
    if m:
        return _fix_named_part(text[:m.start()], log, keep) + text[m.start():]
    return _fix_named_part(text, log, keep)


def _fix_named_part(text: str, log: list | None = None, keep=None) -> str:
    if not text or "matrix" not in text:
        return text
    defs: dict = {}
    bad_names = set()
    for m in _DEF.finditer(text):
        M = _num_matrix(m.group(3))
        if M is None:
            continue
        name = m.group(1)
        if name in defs and defs[name] != M:
            bad_names.add(name)
        defs.setdefault(name, M)
    for n in bad_names:
        defs.pop(n, None)
    if not defs:
        return text
    edits = []  # (start, end, new)
    for m in _PROD_CLAIM.finditer(text):
        X, Y = m.group(1), m.group(2)
        C = _num_matrix(m.group(4))
        if not _whole_lhs(text, m.start()) or (keep is not None and keep(m.group(4))):
            continue  # 「P^{-1}AP = …」の AP は積 AP の主張ではない（g046）。確かめ済みの行列も書きかえない
        if _PRODUCT_NEXT.match(text, m.end()):
            continue  # 「BA = (…)(…) = …」：右辺は行列の積の式の始まりで、BA の値の主張ではない
        if X in defs and Y in defs and C is not None and len(defs[X][0]) == len(defs[Y]):
            P = _mul(defs[X], defs[Y])
            if [len(P), len(P[0])] == [len(C), len(C[0])] and P != C:
                s, e = m.span(4)
                edits.append((m.start(3) - len("\\begin{"), m.end(), f"{_mat_md(m.group(3), P)}"))
                if log is not None:
                    log.append({"claim": f"{X}{Y}", "wrote": m.group(4)[:60], "fixed": str(P)})
    for m in _INV_CLAIM.finditer(text):
        X = m.group(1)
        C = _num_matrix(m.group(3))
        if not _whole_lhs(text, m.start()) or (keep is not None and keep(m.group(3))):
            continue  # 「BA^{-1} = …」「(AB)^{-1}」の一部の A^{-1} ではない
        if _PRODUCT_NEXT.match(text, m.end()):
            continue  # 「A^{-1} = (…)(…)」：右辺は積の式
        if X in defs and C is not None and len(defs[X]) == len(defs[X][0]):
            P = _inv(defs[X])
            if P is not None and [len(P), len(P[0])] == [len(C), len(C[0])] and P != C:
                edits.append((m.start(2) - len("\\begin{"), m.end(), _mat_md(m.group(2), P)))
                if log is not None:
                    log.append({"claim": f"{X}^-1", "wrote": m.group(3)[:60], "fixed": str(P)})
    for m in _DET_CLAIM.finditer(text):
        X = m.group(1)
        start = max(text.rfind("。", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
        end_ = min([i for i in (text.find("。", m.end()), text.find("\n", m.end())) if i >= 0] or [len(text)])
        if _CONDITIONAL.search(text[start:end_]):
            continue  # 「|A| = 0 なら」「|A| ≠ 0 のとき」のような条件の文は、特定の行列の値の主張ではない
        if _TIMES_NEXT.match(text, m.end()):
            continue  # 「|A| = 7 × (1 行目と 1 列目を除いた行列式)」：展開の途中の式で、|A| の値の主張ではない（hold3 e030 ほか）
        if X in defs and len(defs[X]) == len(defs[X][0]) <= 4:
            from fractions import Fraction
            try:
                v = Fraction(m.group(2).replace(" ", ""))
            except ValueError:
                continue
            d = _det(defs[X])
            if d != v:
                edits.append((m.start(2), m.end(2), _fmt(d) if "\\frac" not in _fmt(d) else str(d)))
                if log is not None:
                    log.append({"claim": f"|{X}|", "wrote": m.group(2), "fixed": str(d)})
    for s, e, new in sorted(edits, reverse=True):
        # \begin{ の位置から置きかえる（行列全体を入れ替える）
        text = text[:s] + new + text[e:]
    return text
