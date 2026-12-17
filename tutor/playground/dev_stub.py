"""画面の確認用の偽バックエンド（`PLAYGROUND_STUB=1` のときだけ server.py が使う）。

本物の `v2.turn.handle_turn` と同じ形（契約）で、応答の kind をひととおり返す。中身は固定の文面で、計算はしない。
- 「固有値って何」               → clarify（選択肢3個＋おまかせ）
- 選択肢・「行列式」・グリッドの行列 → answer（echo＋手順＋確認問題）
- 確認問題への答え               → check_result（3 なら正解）
- 「逆行列を求めて」（行列なし）    → request_input
- 「固有値と固有ベクトル」         → confirm_matrix
- 「x+y=1」                     → answer（手順6段：畳み込みの確認）
- 「順番」「なぜ」                → answer（概念・理由。notice つき）
- 「error」                      → error
- それ以外                       → short
"""
from __future__ import annotations

import os
import time

DELAY_SEC = float(os.environ.get("PLAYGROUND_STUB_DELAY", "0.6"))

DET_A = r"\begin{pmatrix}1&2&3\\2&5&3\\1&0&8\end{pmatrix}"


# ---------------------------------------------------------------- テンプレート図（動く図）
# 静止図は本物の v2.figtemplates があればそれで描く（作りかけでも落ちないように、だめなら簡単な代わりの図）

def _static_svg(template: str, data: dict) -> str:
    try:
        from v2 import figtemplates as ft  # tutor/core は server.py が sys.path に入れている

        if template == "eigen":
            return ft.eigen(data["A"], [(e["lambda"], tuple(e["v"])) for e in data["eigs"]])["svg"]
        if template == "linmap":
            return ft.linmap(data["A"])["svg"]
        if template == "solve":
            first = data["steps"][0]["rows"]
            return ft.solve_lines([tuple(r) for r in first], data["case"], data.get("solution"))["svg"]
    except Exception:  # noqa: BLE001 — 画面確認用なので代わりの図で続ける
        pass
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="360" height="200" viewBox="0 0 360 200">'
            '<rect x="1" y="1" width="358" height="198" fill="#fff" stroke="#ddd"/>'
            f'<text x="180" y="105" text-anchor="middle" font-size="14" fill="#555">（静止図：{template}）</text></svg>')


TPL_TEXT = {
    "eigen": ("x を回すと Ax の向きが変わる。x と Ax が同じ直線に乗る方向が固有ベクトル。",
              "x と Ax の矢印が一直線に重なる瞬間",
              "固有ベクトルは、A をかけても向きが変わらない（同じ直線に乗る）ベクトル。"),
    "linmap": ("単位正方形が A によって平行四辺形に変わる。面積の倍率が det A。",
               "正方形の面積と F の字の向き",
               "det A は面積の倍率。負なら向きが裏返り、0 なら平面がつぶれる。"),
    "solve": ("行基本変形で直線は動くが、交点（解）は動かない。",
              "段を進めても黒い点（解）の位置が変わらないこと",
              "行基本変形は解を変えない。だから掃き出しで解が求められる。"),
}


SOLVE_CAPTION = {"none": "行基本変形を進めると 0x + 0y = 1 の行が出る。どの点も満たさないので解なし。",
                 "infinite": "2本の直線が重なっている。2行目は 0x + 0y = 0 になり、1本だけが残る（解は無数）。"}


def _tfig(fid: str, template: str, data: dict, where: str) -> dict:
    caption, look, learn = TPL_TEXT[template]
    if template == "solve" and data.get("case") in SOLVE_CAPTION:
        caption = SOLVE_CAPTION[data["case"]]
        look = "2行目の直線がどうなるか"
    return {"id": fid, "kind": "template", "template": template, "anim": True, "svg": _static_svg(template, data),
            "caption": caption, "look": look, "learn": learn, "where": where, "data": data}


EIGEN_DATA = {"A": [["1", "1"], ["4", "1"]], "eigs": [{"lambda": "3", "v": ["1", "2"]}, {"lambda": "-1", "v": ["1", "-2"]}]}
LINMAP_DATA = {
    "pos": {"A": [["2", "1"], ["1", "2"]], "det": "3"},
    "neg": {"A": [["1", "2"], ["2", "1"]], "det": "-3"},
    "zero": {"A": [["1", "2"], ["1/2", "1"]], "det": "0"},
}
SOLVE_UNIQUE = {"case": "unique", "solution": ["2", "1"], "steps": [
    {"label": "もとの式", "rows": [["1", "1", "3"], ["1", "-1", "1"]], "text": "x + y = 3 ／ x − y = 1"},
    {"label": "2行 + 1行 × (−1)（Ⅰ）", "rows": [["1", "1", "3"], ["0", "-2", "-2"]], "text": "x + y = 3 ／ −2y = −2"},
    {"label": "2行 × (−1/2)（Ⅱ）", "rows": [["1", "1", "3"], ["0", "1", "1"]], "text": "x + y = 3 ／ y = 1"},
    {"label": "1行 + 2行 × (−1)（Ⅰ）", "rows": [["1", "0", "2"], ["0", "1", "1"]], "text": "x = 2 ／ y = 1"},
]}
SOLVE_NONE = {"case": "none", "solution": None, "steps": [
    {"label": "もとの式", "rows": [["1", "1", "1"], ["2", "2", "3"]], "text": "x + y = 1 ／ 2x + 2y = 3"},
    {"label": "2行 + 1行 × (−2)（Ⅰ）", "rows": [["1", "1", "1"], ["0", "0", "1"]], "text": "x + y = 1 ／ 0x + 0y = 1"},
]}
SOLVE_INF = {"case": "infinite", "solution": None, "steps": [
    {"label": "もとの式", "rows": [["1", "2", "2"], ["1/2", "1", "1"]], "text": "x + 2y = 2 ／ (1/2)x + y = 1"},
    {"label": "2行 + 1行 × (−1/2)（Ⅰ）", "rows": [["1", "2", "2"], ["0", "0", "0"]], "text": "x + 2y = 2 ／ 0x + 0y = 0"},
]}


def _template_answer(kind: str) -> dict:
    if kind == "eigen":
        figs = [_tfig("T1", "eigen", EIGEN_DATA, "システムが描いた図（教科書 例題4.1 の行列）")]
        text = ("固有ベクトルは、$A$ をかけても向きが変わらないベクトルです。\n\n[[fig:T1]]\n\n"
                "$A=\\begin{pmatrix}1&1\\\\4&1\\end{pmatrix}$ では、$(1,2)$ の方向で $A\\boldsymbol{x}=3\\boldsymbol{x}$、"
                "$(1,-2)$ の方向で $A\\boldsymbol{x}=-\\boldsymbol{x}$ になります。")
    elif kind.startswith("linmap"):
        which = kind.split(":")[1]
        d = LINMAP_DATA[which]
        figs = [_tfig("T1", "linmap", d, "システムが描いた図（教科書 3.2節）")]
        text = f"行列 $A$ は平面の1次変換です。単位正方形の面積は $|\\det A|$ 倍になります（ここでは $\\det A = {d['det']}$）。\n\n[[fig:T1]]"
    elif kind == "two":
        figs = [_tfig("T1", "eigen", EIGEN_DATA, "システムが描いた図（教科書 例題4.1 の行列）"),
                _tfig("T2", "linmap", LINMAP_DATA["neg"], "システムが描いた図（教科書 3.2節）")]
        text = "図を2枚並べます。\n\n[[fig:T1]]\n\nもう1枚は行列式です。\n\n[[fig:T2]]"
    else:
        d = SOLVE_INF if kind == "solve:inf" else SOLVE_UNIQUE
        figs = [_tfig("T1", "solve", d, "システムが描いた図（教科書 2.3節）")]
        text = "連立方程式の1つ1つの式は平面上の直線です。掃き出しの各段を図で見ます。\n\n[[fig:T1]]"
    return _base("answer", text, "concept", figures=figs, citations=[{"label": "教科書 4.1節 例題4.1", "section": "4.1"}])



def _base(kind: str, text_md: str, route: str, **kw) -> dict:
    resp = {
        "kind": kind,
        "text_md": text_md,
        "echo": None,
        "steps": [],
        "options": [],
        "allow_free_text": True,
        "check_question": None,
        "chips": [],
        "citations": [],
        "notice": None,
        "debug": {
            "route": route,
            "type_json": {"type": "T4" if route == "calc" else "T1", "stub": True},
            "ambiguity": {},
            "extraction": {},
            "calc_result": {},
            "verify": {"numbers_found": [], "not_allowed": [], "regenerations": 0, "fallback_used": False},
            "char_count": len(text_md),
            "timings_ms": {"m1": 412, "retrieval": 230, "extract": 0, "sympy": 0, "generate": 1880, "verify": 6, "total": 2528},
        },
    }
    resp.update(kw)
    return resp


def _clarify() -> dict:
    return _base(
        "clarify",
        "固有値は、行列 $A$ をかけても向きが変わらないベクトル $\\boldsymbol{x}$ が、何倍に伸び縮みするかを表す数 $\\lambda$ です"
        "（$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$）。\n\n教科書では、この先を3つの方向から説明しています。続きはどれにしますか？",
        "clarify",
        options=[
            {"id": "opt1", "label": "$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$ が図で何を意味するか"},
            {"id": "opt2", "label": "2×2 の行列で固有値を求める手順"},
            {"id": "opt3", "label": "固有値を求めると何に使えるか（対角化）"},
            {"id": "omakase", "label": "おまかせ"},
        ],
        debug={
            **_base("x", "", "clarify")["debug"],
            "ambiguity": {
                "kind": "goal",
                "interpretations": ["image", "procedure", "use"],
                "top_sections": {"image": ["4.1"], "procedure": ["4.1 例題4.1"], "use": ["4.3"]},
                "reason": "検索結果が定義・計算・対角化の節に割れた",
            },
            "char_count": 96,
        },
    )


def _det_answer(matrix_latex: str = DET_A, op_ja: str = "行列式") -> dict:
    return _base(
        "answer",
        "行基本変形で上三角行列にして、対角成分の積を求めます。\n\n"
        "答えは $\\det A = -1$ です。余因子展開でも $-1$ になり、一致します。",
        "calc",
        echo={"latex": f"A = {matrix_latex}", "operation_ja": op_ja},
        steps=[
            {"id": "S1", "label": "1列目の (2,1)・(3,1) 成分を0にする", "ops": ["2行 − 2×1行", "3行 − 1行"],
             "after_latex": r"\begin{pmatrix}1&2&3\\0&1&-3\\0&-2&5\end{pmatrix}"},
            {"id": "S2", "label": "(3,2) 成分を0にする", "ops": ["3行 + 2×2行"],
             "after_latex": r"\begin{pmatrix}1&2&3\\0&1&-3\\0&0&-1\end{pmatrix}"},
            {"id": "S3", "label": "対角成分の積を求める", "ops": ["1 × 1 × (−1)"], "after_latex": r"\det A = -1"},
        ],
        check_question={
            "id": "cq1",
            "text_md": "同じ手順で $\\begin{pmatrix}1&1&2\\\\2&3&5\\\\1&0&4\\end{pmatrix}$ の行列式は？",
            "answer_format": "number",
        },
        chips=[{"id": "more_detail", "label": "もっと詳しく"}, {"id": "open_textbook", "label": "教科書の該当箇所を開く"}],
        citations=[{"label": "教科書 3.1節 例題3.1", "section": "3.1"}],
        debug={
            **_base("x", "", "calc")["debug"],
            "extraction": {"operation": "det", "matrices": {"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]},
                           "check": {"ok": True, "votes": 3}},
            "calc_result": {"ok": True, "value": "-1", "steps": 3},
            "verify": {"numbers_found": ["-1", "1", "2", "3"], "not_allowed": [], "regenerations": 0, "fallback_used": False},
            "char_count": 82,
            "timings_ms": {"m1": 380, "retrieval": 210, "extract": 920, "sympy": 14, "generate": 1650, "verify": 5, "total": 3179},
        },
    )


def _solve_unique_answer() -> dict:
    mats = [r"\left(\begin{array}{cc|c}1&1&3\\1&-1&1\end{array}\right)",
            r"\left(\begin{array}{cc|c}1&1&3\\0&-2&-2\end{array}\right)",
            r"\left(\begin{array}{cc|c}1&1&3\\0&1&1\end{array}\right)",
            r"\left(\begin{array}{cc|c}1&0&2\\0&1&1\end{array}\right)"]
    labels = ["拡大係数行列を書く", "2行目の1列目を0にする", "2行目の対角成分を1にする", "1行目の2列目を0にする"]
    ops = [[], ["2行 − 1行"], ["2行 × (−1/2)"], ["1行 − 2行"]]
    steps = [{"id": f"S{i}", "label": lab, "ops": o, "after_latex": m}
             for i, (lab, m, o) in enumerate(zip(labels, mats, ops), 1)]
    return _base(
        "answer",
        "掃き出し法で拡大係数行列を簡単にします。答えは $x = 2,\\ y = 1$ です。",
        "calc",
        echo={"latex": mats[0], "operation_ja": "連立方程式を解く（拡大係数行列）"},
        steps=steps,
        figures=[_tfig("T1", "solve", SOLVE_UNIQUE, "システムが描いた図（いま解いた式）")],
        check_question={"id": "cq3", "text_md": "$x + y = 5,\\ x - y = 1$ の解の $x$ は？", "answer_format": "number"},
        citations=[{"label": "教科書 2.3節", "section": "2.3"}],
    )


def _solve_answer() -> dict:
    steps = []
    mats = [
        r"\left(\begin{array}{cc|c}1&1&1\\2&2&3\end{array}\right)",
        r"\left(\begin{array}{cc|c}1&1&1\\0&0&1\end{array}\right)",
        r"0x + 0y = 1",
        r"\text{rank}\,A = 1",
        r"\text{rank}\,(A\,|\,\boldsymbol{b}) = 2",
        r"\text{rank}\,A \neq \text{rank}\,(A\,|\,\boldsymbol{b})",
    ]
    labels = ["拡大係数行列を書く", "2行目の1列目を0にする", "2行目を式に戻す", "係数行列の階数を見る",
              "拡大係数行列の階数を見る", "階数を比べて解の有無を決める"]
    ops = [[], ["2行 − 2×1行"], [], [], [], []]
    for i, (lab, m, o) in enumerate(zip(labels, mats, ops), 1):
        steps.append({"id": f"S{i}", "label": lab, "ops": o, "after_latex": m})
    return _base(
        "answer",
        "掃き出し法で拡大係数行列を簡単にします。最後に $0=1$ の行が出るので、**この連立方程式には解がありません**。",
        "calc",
        echo={"latex": r"\left(\begin{array}{cc|c}1&1&1\\2&2&3\end{array}\right)", "operation_ja": "連立方程式を解く（拡大係数行列）"},
        steps=steps,
        figures=[_tfig("T1", "solve", SOLVE_NONE, "システムが描いた図（いま解いた式）")],
        citations=[{"label": "教科書 2.3節 定理2.4", "section": "2.3"}],
    )


def _concept_answer() -> dict:
    return _base(
        "answer",
        "**よくある誤解**：行列の積は順番を入れ替えても同じ。\n\n**違います。** 一般に $AB \\neq BA$ です。\n\n"
        "例えば $A=\\begin{pmatrix}1&1\\\\0&1\\end{pmatrix}$, $B=\\begin{pmatrix}1&0\\\\1&1\\end{pmatrix}$ とすると\n\n"
        "$$AB=\\begin{pmatrix}2&1\\\\1&1\\end{pmatrix},\\quad BA=\\begin{pmatrix}1&1\\\\1&2\\end{pmatrix}$$\n\n"
        "となり、一致しません。積 $AB$ の $(i,j)$ 成分は「$A$ の $i$ 行」と「$B$ の $j$ 列」から作るので、順番を変えると使う行と列が変わるからです。",
        "concept",
        notice="この部分は確かめきれていません。教科書 1.3節の定義で確認してください。",
        check_question={"id": "cq2", "text_md": "$A=\\begin{pmatrix}0&1\\\\0&0\\end{pmatrix}$ のとき、$AB=BA$ となる $B$ はありますか？（はい／いいえ）",
                        "answer_format": "yes_no"},
        chips=[{"id": "another_example", "label": "別の例を見る"}],
        citations=[{"label": "教科書 1.3節 (1.5)式", "section": "1.3"}],
    )


def _request_input(op_ja: str = "逆行列") -> dict:
    return _base(
        "request_input",
        f"{op_ja}を計算するので、行列を教えてください。下の欄に入れるか、「1 2 / 3 4」のように書いてもらえれば大丈夫です。",
        "calc",
    )


def _confirm_matrix() -> dict:
    return _base(
        "confirm_matrix",
        "読み取った行列を確認させてください。**2行目は $(4, 1)$** で合っていますか？",
        "calc",
        echo={"latex": r"A = \begin{pmatrix}1&1\\4&1\end{pmatrix}", "operation_ja": "固有値・固有ベクトル"},
        options=[{"id": "confirm_yes", "label": "合っている"}, {"id": "confirm_no", "label": "違う（直す）"}],
    )


def _check_result(answer: str) -> dict:
    ok = answer.strip() in ("3", "３")
    if ok:
        text = "**正解です。** 1列目を先に0にしてから (3,2) 成分を消す、同じ順の行基本変形が効いています。"
        chips = [{"id": "next_problem", "label": "次の問題"}, {"id": "more_detail", "label": "もっと詳しく"}]
    else:
        text = f"「{answer}」ではありません。**(3,2) 成分を0にするときの符号**の所が違います。途中の行列を送ってくれれば、もう一度確かめます。"
        chips = [{"id": "retry", "label": "もう一度"}, {"id": "show_solution", "label": "解き方を見る"}]
    r = _base("check_result", text, "check_answer", chips=chips)
    r["debug"]["check"] = {"expected": "3", "given": answer, "correct": ok}
    return r


def _short() -> dict:
    return _base("short", "線形代数の質問なら答えられます。行列や式を書いて聞いてみてください。", "other")


# 進み具合の見本（画面の確認用。本物は v2.turn.STAGES）
STUB_STAGES = [("m1", "質問を読んでいます", "質問を読んだ"), ("retrieval", "教科書を探しています", "教科書を探した"),
               ("judge", "教科書に答えが書いてあるか確かめています", "教科書に答えがあるか確かめた"),
               ("generate", "回答を書いています", "回答を書いた"), ("verify", "数・用語・図の説明を確かめています", "確かめた")]


def handle_turn(state: dict, request: dict, on_progress=None) -> tuple[dict, dict]:
    if on_progress is not None:
        t0 = time.monotonic()
        for key, now, done in STUB_STAGES:
            on_progress({"type": "stage", "key": key, "label": now, "done_label": done,
                         "elapsed_ms": int((time.monotonic() - t0) * 1000)})
            time.sleep(max(DELAY_SEC, 1.0) / len(STUB_STAGES))
    elif DELAY_SEC > 0:
        time.sleep(DELAY_SEC)
    state = dict(state or {})
    state["turns"] = state.get("turns", 0) + 1
    text = (request.get("text") or "").strip()
    choice = request.get("choice_id")
    matrix = request.get("matrix")
    answer = request.get("answer")

    if answer is not None and state.get("pending_check"):
        resp = _check_result(str(answer))
        state.pop("pending_check", None)
    elif matrix:
        rows = matrix.get("rows") or []
        latex = r"\begin{pmatrix}" + r"\\".join("&".join(str(c) for c in r) for r in rows) + r"\end{pmatrix}"
        op_ja = {"det": "行列式", "inverse": "逆行列", "rank": "階数", "solve": "連立方程式を解く（拡大係数行列）",
                 "eigen": "固有値・固有ベクトル", "diagonalize": "対角化"}.get(matrix.get("operation") or "", "（操作の指定なし）")
        resp = _det_answer(latex, op_ja)
        resp["echo"]["latex"] = f"{matrix.get('name') or 'A'} = {latex}"
    elif choice in ("opt2", "omakase", "confirm_yes"):
        resp = _det_answer()
    elif choice == "confirm_no":
        resp = _request_input("固有値・固有ベクトル")
    elif choice:
        resp = _concept_answer()
    elif "図をふたつ" in text:
        resp = _template_answer("two")
    elif "固有ベクトル" in text and "図" in text:
        resp = _template_answer("eigen")
    elif "裏返る" in text:
        resp = _template_answer("linmap:neg")
    elif "つぶれる" in text:
        resp = _template_answer("linmap:zero")
    elif "1次変換" in text and "図" in text:
        resp = _template_answer("linmap:pos")
    elif "無数" in text:
        resp = _template_answer("solve:inf")
    elif "連立方程式" in text and "図" in text:
        resp = _template_answer("solve")
    elif "x+y=3" in text.replace(" ", ""):
        resp = _solve_unique_answer()
    elif "error" in text.lower():
        resp = _base("error", "スタブのエラーです（`error` を含む入力）。", "other")
    elif "固有値って" in text or "固有値とは" in text:
        resp = _clarify()
    elif "固有ベクトル" in text:
        resp = _confirm_matrix()
    elif "行列式" in text:
        resp = _det_answer()
    elif "逆行列" in text:
        resp = _request_input()
    elif "x+y" in text.replace(" ", ""):
        resp = _solve_answer()
    elif "順番" in text or "なぜ" in text:
        resp = _concept_answer()
    else:
        resp = _short()

    if resp.get("check_question"):
        state["pending_check"] = resp["check_question"]["id"]
    state["last_kind"] = resp["kind"]
    return resp, state
