"""教科書の用語表と食い違う書き方を、規則で見つける（検査 3）。

調査（rag/reports/tutor_v2_det_answer_investigation.md、tutor_v2_think_vs_nothink/）で実際に出た誤りから作った:
- 行基本変形の番号の取り違え（モデルの事前知識は Ⅰ と Ⅲ が教科書と逆）
- 「入れ替え（Ⅲ）でも行列式の値は変わらない」
- 「三角行列（対角成分以外が0）」（それは対角行列）
- 「ピボットは左下がり」（右下がり）
見つかったら、正しい書き方を添えて1回だけ書き直させる。規則は見つかった誤りに合わせて足していく。
"""
from __future__ import annotations

import re

# 行基本変形の中身の見分け（文の一部から）
_SWAP = re.compile(r"入れ替|入れかえ|入替|交換|↔|\\leftrightarrow")
_ADD = re.compile(r"加え|足す|足し|加算|[＋+]\s*\d*\s*×?|行\s*[−\-]\s*\d*\s*×?\s*\d*\s*行")
_SCALE = re.compile(r"(?<!の)(?:[kｋ]|定数|\d+)\s*倍(?:する|にする|して)|行\s*×\s*\(?[−\-]?\d")
_KIND = {"Ⅰ": "add", "Ⅱ": "scale", "Ⅲ": "swap"}
_RIGHT = {"add": "i 行に j 行の k 倍を加える", "scale": "i 行を k 倍する", "swap": "i 行と j 行を入れ替える"}
_NAME = {"add": "Ⅰ", "scale": "Ⅱ", "swap": "Ⅲ"}

# 「入れ替え（Ⅰ）」「Ⅰ（i 行と j 行を入れ替える）」「Ⅰ: …」の形
_LABEL_AFTER = re.compile(r"([^。\n（(]{2,30})[（(]\s*(?:行基本変形\s*)?(Ⅰ|Ⅱ|Ⅲ)\s*[）)]")
_LABEL_BEFORE = re.compile(r"(?:行基本変形|操作)?\s*(Ⅰ|Ⅱ|Ⅲ)\s*(?:[（(]([^）)]{2,30})[）)]|[:：]\s*([^。\n]{2,30}))")


def _kind_of(desc: str) -> str | None:
    d = desc or ""
    if _SWAP.search(d):
        return "swap"
    if _ADD.search(d):
        return "add"
    if _SCALE.search(d):
        return "scale"
    return None


def check(text: str) -> list[dict]:
    """見つかった食い違い [{rule, found, fix}]。"""
    t = text or ""
    out: list[dict] = []
    seen = set()

    def add(rule, found, fix):
        key = (rule, found[:40])
        if key not in seen:
            seen.add(key)
            out.append({"rule": rule, "found": found.strip()[:80], "fix": fix})

    for m in _LABEL_AFTER.finditer(t):
        desc, roman = m.group(1), m.group(2)
        k = _kind_of(desc[-16:])
        if k and k != _KIND[roman]:
            add("row_op_label", m.group(0),
                f"教科書では「{_RIGHT[k]}」は行基本変形 {_NAME[k]}（{roman} は「{_RIGHT[_KIND[roman]]}」）")
    for m in _LABEL_BEFORE.finditer(t):
        roman, desc = m.group(1), (m.group(2) or m.group(3) or "")
        k = _kind_of(desc[:16])
        if k and k != _KIND[roman]:
            add("row_op_label", m.group(0),
                f"教科書では行基本変形 {roman} は「{_RIGHT[_KIND[roman]]}」（「{_RIGHT[k]}」は {_NAME[k]}）")

    if re.search(r"\|\|\s*[A-Z]\s*\|\|", t):
        add("abs_det", re.search(r"[^。\n]{0,30}\|\|\s*[A-Z]\s*\|\|[^。\n]{0,10}", t).group(0),
            "行列式の絶対値は ||A|| と書かない（ノルムに見える）。「|A| の絶対値」と言葉で書く")
    m_foreign = re.search(r"[^\n]{0,20}[\uac00-\ud7af\u1100-\u11ff\u0400-\u04ff\u0e00-\u0e7f][^\n]{0,10}", t)
    if m_foreign:
        add("foreign_script", m_foreign.group(0), "日本語以外の文字（韓国語など）が混ざっている。日本語で書く")
    # 冒頭の結論を、あとの補足で自分で訂正している（比較 8 回目 h04：「0 = 0 の場合です」→ 補足で「厳密には…とは限りません」）
    m_self = re.search(r"[^。\n]{0,40}(?:厳密には|正確には)[^。\n]{0,60}(?:限りません|限らない|ではありません|足りません)[^。\n]{0,20}", t)
    if m_self:
        add("self_correction", m_self.group(0),
            "冒頭の結論が、あとで自分で訂正されている。正しい条件を最初の文の結論にし、教科書の言い方（例：掃き出しで 0 = 0 の行が出る）は"
            "その後に「教科書では〜で確かめます」と添える。訂正の文は消す")
    sents = [x for x in re.split(r"[。\n]", t) if x.strip()]
    for i, sent in enumerate(sents):
        window = "".join(sents[max(0, i - 2):i + 1])  # 入れ替えの話が直前の文（間に数式の行があってもよい）にある場合も見る
        mentions_swap = re.search(r"入れ替|入れかえ|交換|Ⅲ", window) or \
            re.search(r"3\.6[^。]*[（(,，、]\s*3\s*[）)]", sent)  # 定理3.6 (3) は入れ替え
        if mentions_swap and re.search(r"行列式", sent) and \
                re.search(r"(値|行列式)は?\s*(?:が)?\s*変わ(?:らない|らず|りません|らなかった)", sent) and \
                not re.search(r"Ⅰ[^Ⅲ]*変わ[らり]|加え[^。]*変わ[らり]|足[しす][^。]*変わ[らり]", sent) and \
                not (re.search(r"3\.6\s*[（(]\s*1\s*[）)]", sent) and not re.search(r"[（(,，、]\s*3\s*[）)]", sent)):
            # 定理3.6 (1)（加える操作）だけを根拠に挙げている文は正しい
            add("swap_det", sent, "行の入れ替え（Ⅲ）をすると、行列式の値は −1 倍になる（定理3.6 (3)）")
        if re.search(r"三角行列\s*[（(]\s*対角成分以外", sent) or re.search(r"対角成分以外[^。]{0,12}0[^。]{0,8}三角行列", sent):
            add("triangular_def", sent, "三角行列は対角成分より下（または上）がすべて 0 の行列。対角成分以外がすべて 0 なのは対角行列")
        if re.search(r"次元[^。]{0,12}\$?\s*1\s*\$?\s*未満", sent):
            add("eigenspace_dim", sent, "固有空間の次元は必ず 1 以上。対角化できないのは、固有空間の次元が重複度より小さいとき")
        if re.search(r"位数", sent):
            add("rank_term", sent, "rank は教科書では「階数」（「位数」ではない）")
        if re.search(r"すべての成分が\s*\$?\s*0\s*\$?\s*(?:では|で)ない", sent):
            add("nonzero_row", sent, "「0 でない行」は、成分のうち少なくとも 1 つが 0 でない行（すべての成分が 0 ではない、という意味ではない）")
        if re.search(r"一次独立[^。]{0,60}平行でない[^。]{0,30}(?:混同|取り違え|誤り|間違)", sent) or \
                re.search(r"平行でない[^。]{0,30}(?:混同|取り違え)[^。]{0,40}一次独立", sent):
            add("independent_parallel", sent,
                "2 つのベクトルでは、一次独立は「平行でない」と同じ意味（違いが出るのは 3 つ以上のとき）")
        if re.search(r"次元[^。]{0,30}重複度\s*(?:以上|より大き)", sent):
            add("eigenspace_mult", sent, "固有空間の次元は重複度以下（1 ≦ 次元 ≦ 重複度）。対角化できるのは、すべての固有値で両者が等しいとき")
        if re.search(r"抜粋|証明参照|(?:例題|定理|例)\s*[0-9０-９]+(?:\.[0-9]+)?\s*(?:の[^。]{0,8})?(?:を参照|参照|を見ると|を見てください)", sent):
            add("invisible_ref", sent, "学生には教科書の抜粋が見えない。参照せず、使う例題・定理の式や行列をこの文の中に書く")
        if (re.search(r"0\s*=\s*0[^。]{0,40}(?:無数|無限)", sent) or re.search(r"(?:無数|無限)[^。]{0,160}0\s*=\s*0", sent)) \
                and not re.search(r"階数|rank|未知数の(?:数|個数)", sent):
            add("infinite_condition", sent, "0 = 0 の行が出ただけでは解が無数とは限らない。係数行列と拡大係数行列の階数が等しく、未知数の個数より小さいとき無数")
        if re.search(r"次元[^。]{0,30}重複度\s*以下[^。]{0,20}(?:確認|確かめ|調べ|必要)", sent):
            add("eigenspace_check", sent, "次元は必ず重複度以下なので、確かめるのは「次元と重複度が等しいか」")
        if re.search(r"よくある誤解", sent) and not re.search(r"思|考え|ではなく|ではありません|誤り|間違|勘違|取り違", sent):
            add("misconception_form", sent, "誤解の中身を「〜と思いがちですが、実際は〜」の形で書く（正しい事実を誤解として書かない）")
        if re.search(r"符号[^。]{0,20}唯一|唯一[^。]{0,20}符号", sent):
            add("sign_only_swap", sent, "行列式の符号が変わるのは入れ替え（Ⅲ）だけではない（Ⅱ で負の数を掛けても変わる）")
        if re.search(r"AB[^。]{0,25}先に\s*\$?\s*A\b[^。]{0,20}(?:次に|あとに|後に|それから)\s*\$?\s*B", sent):
            add("product_order", sent, "AB x = A(Bx) なので、先に B、次に A が作用する（後に作用する行列が左）")
        if re.search(r"(?:=|イコール)\s*\$?\s*で\s*(?:つな|結)[^。]{0,15}(?:よい|いい|構いません|一般的|問題ありません)", sent):
            add("equal_in_sweep", sent, "掃き出し（行基本変形）の途中の行列は = で結ばず → で結ぶ（変形の前後の行列は等しくない）")
        if re.search(r"(?:単独|1\s*つ|一つ)の\s*ベクトル[^。]{0,25}1\s*次従属[^。]{0,12}(?:言いません|言わない|呼ばない)", sent):
            add("single_vector", sent, "1 つのベクトルは、0 のとき 1 次従属、0 でないとき 1 次独立（教科書は r = 1 も定義している）")
        if re.search(r"固有値が\s*1\s*つ(?:しか|だけ)[^。]{0,40}対角化(?:できません|できない)", sent) and not re.search(r"とは限ら", sent):
            add("one_eigenvalue_diag", sent, "固有値が 1 つだけでも対角化できる行列がある（例：2E）。決めるのは 1 次独立な固有ベクトルが n 個あるか")
        if re.search(r"漸近線[^。]{0,25}(?:を超え|と交わ(?!らな)|を越え)", sent):
            add("asymptote", sent, "双曲線は漸近線と交わらず、近づいていくだけ")
        if re.search(r"すべての\s*\$?\s*c_?\{?i\}?\s*\$?\s*が\s*\$?\s*0\s*\$?\s*で(?:は)?ない", sent):
            add("all_nonzero", sent, "1 次従属は「c_i の少なくとも 1 つが 0 でない」こと（「すべての c_i が 0 でない」ではない）")
        if re.search(r"特異行列", sent):
            add("singular_term", sent, "教科書では「正則でない行列」と言う（「特異行列」とは書かない）")
        if re.search(r"ピボット[^。]{0,20}左下がり", sent):
            add("pivot_direction", sent, "階段形のピボット（各行の最初の 0 でない成分）は、下の行ほど右にずれる（右下がり）")
    return out


def feedback(violations: list[dict]) -> str:
    lines = ["次の書き方は教科書と食い違っています。直して書き直してください（ほかの部分は変えなくてよい）:"]
    for v in violations:
        lines.append(f"- 「{v['found']}」→ {v['fix']}")
    return "\n".join(lines)
