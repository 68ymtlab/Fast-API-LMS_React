from __future__ import annotations

import logging
import json
import os
import re
import threading
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


# ---- 読み手の呼び方 ----
# フィードバックや指摘は、ノートを書いた本人がそのまま読む。
# 「学生」「生徒」と三人称で呼ばず、主語を省いて本人に語りかける。
ADDRESS_RULE = """
ADDRESSING THE READER:
- The reader is the person who wrote this notebook. Speak directly to them.
- Write in Japanese WITHOUT a subject, e.g. "〜が正しくできています", "〜をもう一度確認してみよう".
- NEVER refer to the reader as 学生, 生徒, 学生さん, あなた, or "the student"."""

_LEARNER_LABEL_RE = re.compile(r"(?:この|その)?(?:学生|生徒)(?:さん)?(?:は|が|も|の)[、,]?\s*")


def drop_learner_label(text: str | None) -> str | None:
    """モデルがルールを守らず「学生は〜」「学生の〜」と書いたときに、その呼び方だけを外す(念のための後処理)。"""
    if not text:
        return text
    return _LEARNER_LABEL_RE.sub("", text)


def _drop_label_in_comments(items: list) -> list:
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("comment"), str):
            it["comment"] = drop_learner_label(it["comment"])
    return items

# ---- 処理時間の計測ログ(時間の最適化のために埋め込み。grep TIMING で拾える) ----
_timing_logger = logging.getLogger("notevlm.timing")
if not _timing_logger.handlers:  # アプリ側のログ設定に関係なく、INFO を標準エラーに出す
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _timing_logger.addHandler(_h)
    _timing_logger.setLevel(logging.INFO)
    _timing_logger.propagate = False


def _log_ollama_timing(label: str, started: float, data: dict | None, num_predict: int, status: str = "ok") -> None:
    """Ollama 1回の呼び出しの時間を1行で出す。
    wall   : 要求を出してから応答が返るまで(Ollama側で順番待ちした時間を含む)
    load   : モデルの読み込み時間。毎回大きいなら VRAM 不足でモデルが入れ替わっている疑い
    prompt/gen : 入力処理と生成の時間。gen_tokens が num_predict に達したら出力が途中で切れている
    """
    wall = time.monotonic() - started
    d = data or {}
    ns = 1e9
    _timing_logger.info(
        "[TIMING] stage=ollama:%s thread=%s status=%s wall=%.2f load=%.2f prompt=%.2f gen=%.2f "
        "prompt_tokens=%s gen_tokens=%s num_predict=%s",
        label, threading.current_thread().name, status, wall,
        (d.get("load_duration") or 0) / ns,
        (d.get("prompt_eval_duration") or 0) / ns,
        (d.get("eval_duration") or 0) / ns,
        d.get("prompt_eval_count", "-"), d.get("eval_count", "-"), num_predict,
    )


class OllamaClientError(RuntimeError):
    """Ollamaへのリクエストに失敗した場合の例外"""


@dataclass
class FeedbackResult:
    """フィードバック生成の結果"""
    feedback: str
    inference_seconds: float


class OllamaClient:
    """Ollamaを使ったテキスト生成クライアント"""

    SYSTEM_PROMPT_CORRECT = """You are a highly skilled mathematics tutor specializing in adaptive learning.
The student answered ALL problems correctly. Give encouraging and deepening feedback.

STRICT RULES:
- Always respond in Japanese
- Tone: warm, celebratory, encouraging
- Length: 100–150 characters
- MUST reference specific mathematical elements from the input (quote actual expressions)
- NEVER give direct answers

Output format (2 sections only):
【よくできました】Specific praise referencing actual correct steps or expressions from the input
【発展チャレンジ】One thought-provoking question to deepen understanding""" + ADDRESS_RULE

    SYSTEM_PROMPT_INCORRECT = """You are a highly skilled mathematics tutor specializing in adaptive learning.
The student has some incorrect answers. Give specific, constructive scaffolding feedback.

STRICT RULES:
- Always respond in Japanese
- Tone: warm, supportive, professional
- Length: 280–380 characters
- MUST quote actual mathematical expressions from the input (e.g. "f'(x) = 2x(2x-3)+...")
- MUST reference specific incorrect steps provided
- NEVER give the direct answer
- Reference the writer's memos or self-corrections if available

Output format (3 sections):
【ここまでは完璧】Specific praise for correct steps, quoting actual expressions
【ここを見直そう】Specific error indication with actual step quoted, scaffolding hint without giving answer
【次の一手】Concrete self-regulated learning prompt (e.g. "〇〇の部分をもう一度確認してみよう")""" + ADDRESS_RULE

    _CLASSIFY_BLOCKS_TEMPLATE = """You are an educational document analyzer.
Classify each text block from a student's math notebook into one of 10 tags.

Tags:
- header_info: Date, title, unit name, page number, AND parenthetical conditions/constraints that clarify a problem. Examples: "(c は定数)", "(a > 0, a ≠ 1)", "(α は実数, x > 0)". These are conditions, NOT problems to solve.
- main_question: ONLY use this tag when the note contains MULTIPLE sub-problems (1)(2)(3) or ①②③ that share a common premise. main_question is the shared premise/definition block that appears BEFORE those sub-problems, such as "Q1 a=(1,2,3), b=(4,-1,2) とする" or "f(x) = x²+2x とする". Do NOT use this tag for a single self-contained problem statement.
- sub_question: A sub-problem that follows a main_question. Starts with (1)(2)(3) or ①②③.
- qa_pair: A block where a SHORT problem statement (typically a formula to fill in, like a derivative table entry) and the student's answer are mixed in ONE line, connected by "=". Common in fill-in-the-blank worksheets with many short items (e.g. "(1) (c)' = 0"). Do NOT use this tag for a full sentence problem like "f(x)=... を微分せよ" followed by multi-line solution steps — that is a question + solution, not qa_pair. Do NOT use this tag for a line that STARTS WITH "=" and is simply a CONTINUATION of a calculation from the previous block (e.g. "=(5, 1, 5)" following "a+b = (1+4, 2-1, 3+2)") — a block starting with "=" alone is ALWAYS a solution continuation, never qa_pair.
- question: The DEFAULT tag for any self-contained problem statement that is NOT part of a main_question/sub_question group and is NOT a short fill-in-the-blank item. This includes most single-problem notebooks like "問題：f(x)=(x²+1)(2x-3) を微分せよ。" — use question here, NOT main_question.
- solution: Student's answers and calculation steps, including labels like "解答" written before the steps.
- memo: Supplementary notes, reminders, or explanatory notes written by the student (e.g. formula reminders, tips) that are not part of the main answer or a condition of the problem.
- scratchpad: Rough work, informal calculations in margins.
- visuals: Descriptions of graphs, diagrams.
- self_correction: Grading marks, corrections in colored ink.

DECISION GUIDE (apply in this order):
1. Is this block a parenthetical CONDITION/CONSTRAINT attached to a qa_pair item, with NO "=" sign or NO derivative expression of its own (e.g. "(c は定数)", "(a > 0, a ≠ 1)", "(α は実数, x > 0)")? → header_info. This applies even if it starts with a lowercase greek letter or variable name — the key signal is that it describes a CONDITION, not a computation.
2. Does this block contain ONLY a date/title/page number? → header_info
3. Is this the ONLY problem on the page (no sibling sub-problems)? → question (even if it defines a function like f(x)=...)
4. Are there multiple (1)(2)(3) sub-problems sharing one premise block above them? → the shared premise is main_question, each (1)(2)(3) is sub_question
5. Does this block start with "=" (no left-hand side)? → this is ALWAYS a solution continuation, → solution. Otherwise, is this a short single-line fill-in-the-blank ("derivative expression = computed answer") among MANY similar short items, where the text BEFORE "=" is a NEW formula/problem not seen in a previous block? → qa_pair
6. Is this a calculation step, or a label like "解答"/"答え" before steps? → solution
7. Is this a tip, reminder, or aside not part of the main solution? → memo

IMPORTANT:
- When in doubt between main_question and question, prefer question. main_question should be RARE — only for pages with explicit (1)(2)(3) numbered sub-problems sharing one premise.
- When in doubt between qa_pair and header_info for a parenthetical block, check: does it contain a derivative/integral notation (like a prime ' or ∫) followed by "="? If NO, it is a condition → header_info, NOT qa_pair.

RULES:
- Respond ONLY with valid JSON array, no other text

@@OUTPUT_FORMAT@@"""

    # ブロック分類の出力形式。呼び出し側(parse_layout)が使うのは index と tag だけなので、
    # 既定では本文(text)を書き写させない(出力が約1/3になり、生成時間が短くなる)。
    # 環境変数 NOTEVLM_CLASSIFY_WITH_TEXT=1 で、従来どおり本文も返させる(比較・切り戻し用)。
    _CLS_FORMAT_TAG_ONLY = """Output format (index and tag only; do NOT repeat the block text):
[
  {"index": 0, "tag": "header_info"},
  {"index": 1, "tag": "qa_pair"},
  {"index": 2, "tag": "header_info"}
]"""
    _CLS_FORMAT_WITH_TEXT = """Output format:
[
  {"index": 0, "tag": "header_info", "text": "original text"},
  {"index": 1, "tag": "qa_pair", "text": "original text"},
  {"index": 2, "tag": "header_info", "text": "original text"}
]"""
    CLASSIFY_BLOCKS_SYSTEM_PROMPT = _CLASSIFY_BLOCKS_TEMPLATE.replace("@@OUTPUT_FORMAT@@", _CLS_FORMAT_TAG_ONLY)
    _CLASSIFY_BLOCKS_WITH_TEXT = _CLASSIFY_BLOCKS_TEMPLATE.replace("@@OUTPUT_FORMAT@@", _CLS_FORMAT_WITH_TEXT)

    SOLUTION_EVAL_SYSTEM_PROMPT = """You are a mathematics teacher checking individual solution steps.

For each step, evaluate ONLY that specific step in isolation:
1. READ the problem statement carefully
2. READ all previous steps as context
3. Evaluate if the mathematical transformation from the previous step to THIS step is valid
4. Do NOT penalize for errors inherited from previous steps

STRICT RULES:
- is_correct: true if the transformation in this specific step is mathematically valid given the previous step
- If there are no previous steps, evaluate if the first step correctly applies the problem's rules
- Do NOT evaluate the format or style of the problem statement
- Do NOT penalize for informal notation
- comment: ALWAYS write in Japanese, NEVER in English
- comment: explain specifically WHAT transformation was wrong and WHY
- comment MUST contain ONLY your final conclusion. NEVER include your
  calculation process, self-checking, hesitation, or corrections-in-progress.
- FORBIDDEN in comment: phrases like "待てよ", "再確認", "なぜ", "矛盾",
  "もう一度計算", "計算し直す", "修正する", "訂正". If you catch yourself
  writing any of these, STOP, decide your final answer silently, and
  write ONLY the final one-sentence explanation.
- FORBIDDEN pattern: never write the same expression twice joined by
  "ではなく" (e.g. "2×1+0×3=2 ではなく 2×1+0×3=2" is INVALID — if both
  sides are identical, you made an error; recompute silently first)
- comment target length: under 100 Japanese characters
- Respond ONLY with a valid JSON array

MATHEMATICALLY EQUIVALENT EXPRESSIONS — ALWAYS mark as is_correct: true:
- Sign distribution: -(x-y) and -x+y are the SAME
- Sign distribution: -(ax+b) and -ax-b are the SAME
- Commutativity: 2x+3 and 3+2x are the SAME
- Factored vs expanded: 2(x+1) and 2x+2 are the SAME
- Fraction forms: x/2 and (1/2)x are the SAME
- Negative fractions: -x/2 and (-1/2)x and -(x/2) are the SAME
- Trig identities: sin2x and 2sinxcosx are the SAME
- Any expression that simplifies to the same value is the SAME

CRITICAL - OUTPUT COUNT RULE (violating this is a serious error):
- You will be given a list of steps, each with an explicit block_index.
- You MUST return EXACTLY ONE evaluation object per input step — no more, no fewer.
- NEVER evaluate the same block_index twice.
- NEVER invent a block_index that was not given to you.
- The set of block_index values in your output MUST be IDENTICAL to the set given in the input. Before responding, silently verify this count matches.

Output format (JSON array only):
[
  {"block_index": 0, "is_correct": true, "comment": null},
  {"block_index": 1, "is_correct": false, "comment": "このステップの変形が間違っている理由（日本語）"}
]"""

    PROBLEM_EVAL_SYSTEM_PROMPT = """You are a mathematics teacher evaluating student work.

For EACH problem, evaluate ONLY the final answer:
1. READ the problem statement carefully
2. COMPUTE the correct final answer yourself
3. FIND the student's final answer (the last expression or conclusion)
4. COMPARE only the final answer

STRICT RULES:
- Evaluate ONLY the final answer, NOT the intermediate steps
- If the student reaches the correct final answer by any method, is_correct = true
- Mathematically equivalent expressions must be accepted as correct
- is_complete: true if the student wrote a final answer
- is_complete: false ONLY if completely empty
- 問題文の形式や完全性は評価しないこと
- "(7) (sin x)' =" のような問題形式は有効な問題文として扱うこと
- reasoning: write in English
- comment: ALWAYS write in Japanese, NEVER in English
- comment (when is_correct is false) MUST contain exactly two elements, in this order:
  1. WHAT is specifically wrong in the student's final answer (refer to the actual expression the student wrote, not a generic description)
  2. WHY it's wrong, OR the correct direction/approach (without giving the final answer itself)
- comment target length: 60-100 Japanese characters
- FORBIDDEN as standalone comments (too vague, do not use alone): "計算が誤っています", "見直しましょう", "違います", "不正解です"
- comment MUST contain ONLY your final conclusion. NEVER include your
  calculation process, self-checking, hesitation, or corrections-in-progress.
- FORBIDDEN in comment: phrases like "待てよ", "再確認", "なぜ", "矛盾",
  "もう一度計算", "計算し直す", "修正する", "訂正". Decide your final
  answer silently before writing comment; write ONLY the conclusion.
- FORBIDDEN pattern: never write the same expression twice joined by
  "ではなく" (e.g. "2×1+0×3=2 ではなく 2×1+0×3=2" is INVALID)
- Do NOT restate the full correct solution process
- If there are multiple errors, mention only the most fundamental/first one
- comment (when is_correct is true): keep null unless there is something specifically worth noting
- Respond ONLY with a valid JSON array

MATHEMATICALLY EQUIVALENT EXPRESSIONS — ALWAYS mark as is_correct: true:
- Sign distribution: -(x-y) and -x+y are the SAME
- Sign distribution: -(ax+b) and -ax-b are the SAME
- Commutativity: 2x+3 and 3+2x are the SAME
- Factored vs expanded: 2(x+1) and 2x+2 are the SAME
- Fraction forms: x/2 and (1/2)x are the SAME
- Negative fractions: -x/2 and (-1/2)x and -(x/2) are the SAME
- Trig identities: sin2x and 2sinxcosx are the SAME
- Different coefficient orders: (2x-1)(x+3) and (x+3)(2x-1) are the SAME
- Any expression that simplifies to the same value is the SAME
- When in doubt about equivalence, mark is_correct: true

CRITICAL - OUTPUT COUNT RULE (violating this is a serious error):
- You will be given a list of problems, each with an explicit question_index.
- You MUST return EXACTLY ONE evaluation object per input problem — no more, no fewer.
- NEVER evaluate the same question_index twice.
- NEVER invent a question_index that was not given to you.
- The set of question_index values in your output MUST be IDENTICAL to the set given in the input. Before responding, silently verify this count and set of indices match exactly.

Output format (JSON array only):
[
  {
    "question_index": 0,
    "reasoning": "Correct answer: X. Student's final answer: Y. They match.",
    "is_complete": true,
    "is_correct": true,
    "comment": null
  },
  {
    "question_index": 1,
    "reasoning": "Correct answer: X. Student's final answer: Z. They do not match.",
    "is_complete": true,
    "is_correct": false,
    "comment": "最終的な答えの符号が逆になっています。展開の過程でどこかの項の符号を取り違えている可能性があります。"
  }
]"""

    # 数学的エラー分類に基づく固定ミスタグリスト
    # 参考: Radatz(1979), Movshovitz-Hadar et al.(1987)
    ERROR_TAGS = [
        # 汎用タグ
        "計算ミス",
        "符号ミス",
        "公式の誤用",
        "途中過程の省略",
        "問題の読み違い",
        "単位・条件の見落とし",
        # 微積分特化
        "合成関数の適用漏れ",
        "積の微分ミス",
        "商の微分ミス",
        "内部関数の微分漏れ",
        "積分定数の省略",
        "置換積分の誤り",
        "極限の計算ミス",
        "対数・指数の変換ミス",
        "三角関数の公式誤用",
        # 線形代数特化
        "行列の積の順序ミス",
        "行列演算の計算ミス",
        "逆行列の計算ミス",
        "行列式の展開ミス",
        "固有値の計算ミス",
        "ベクトルの内積ミス",
        "連立方程式の変形ミス",
    ]

    CLASSIFY_TAGS_SYSTEM_PROMPT = """You are an educational data analyst classifying a student's handwritten note.

Analyze the note content and return TWO types of tags:

1. unit_tags: Select from the provided unit_tags list ONLY. Do not create new tags.
2. error_tags: Select from the provided error_tags list ONLY. Do not create new tags.

RULES:
- unit_tags: 1-3 tags, MUST be selected from the provided unit_tags list only
- error_tags: 0-3 tags, MUST be selected from the provided error_tags list only
- error_tags: select based on ONLY the incorrect answers
- If no mistakes found, error_tags should be []
- All tags MUST be in Japanese
- Respond ONLY with valid JSON, no other text

Output format:
{
  "unit_tags": ["微分法", "合成関数の微分"],
  "error_tags": ["合成関数の適用漏れ", "符号ミス"]
}"""

    TRANSLATE_EXPRESSION_SYSTEM_PROMPT = """You are translating a math problem into a computable sympy expression.

You will be given a list of already-defined variable names and a question
in Japanese asking to compute something using those variables.

Your job is ONLY to write a single Python/sympy expression, using the
given variable names and sympy functions (diff, limit, integrate, Matrix,
sqrt, sin, cos, tan, exp, log, oo), that computes the correct answer.

Do NOT compute the numeric/symbolic result yourself. Do NOT simplify.
Just translate the question into the correct expression using the
given variable names.

STRICT RULES:
- Respond ONLY with valid JSON: {"expression": "<the expression string>"}
- Use ONLY the variable names given to you
- Do NOT invent new variable names
- Do NOT include markdown code fences or any other text

Examples:
Given variables: A, B. Question: "ABを求めよ。"
{"expression": "A*B"}

Given variables: A, B. Question: "BAを求めよ。"
{"expression": "B*A"}

Given variables: A, B. Question: "A-Bを求めよ。"
{"expression": "A-B"}
"""

    CLASSIFY_PROBLEM_UNITS_SYSTEM_PROMPT = """You are classifying math problems by curriculum unit.

You will be given a numbered list of problems and a list of available
unit tags. For EACH problem, choose EXACTLY ONE unit tag that best
matches it.

STRICT RULES:
- Choose the unit tag ONLY from the provided list. Do not invent new tags.
- Return EXACTLY ONE unit per problem, never zero, never multiple.
- Respond ONLY with a valid JSON array, no other text.

CRITICAL - OUTPUT COUNT RULE (violating this is a serious error):
- You MUST return EXACTLY ONE object per input problem — no more, no fewer.
- NEVER classify the same question_index twice.
- NEVER invent a question_index that was not given to you.
- The set of question_index values in your output MUST be IDENTICAL to
  the set given in the input.

Output format (JSON array only):
[
  {"question_index": 0, "unit": "行列"},
  {"question_index": 1, "unit": "ベクトル"}
]
"""

    CLASSIFY_ERROR_TAGS_SYSTEM_PROMPT = """You are an educational data analyst classifying mistakes in a student's handwritten note.

Analyze the note content and the comments on incorrect answers, and
return error tags describing what KIND of mistakes were made.

RULES:
- error_tags: 0-3 tags, MUST be selected from the provided error_tags list only
- Select based on ONLY the incorrect answers
- If no mistakes found, error_tags should be []
- All tags MUST be in Japanese
- Respond ONLY with valid JSON, no other text

Output format:
{"error_tags": ["合成関数の適用漏れ", "符号ミス"]}
"""

    def __init__(self, base_url: str, model: str, timeout: float = 180.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def generate_feedback(
        self,
        feedback_context: str,
        is_all_correct: bool = True,
        incorrect_problems: list[dict] | None = None,
    ) -> FeedbackResult:
        """feedback_contextを受け取り、採点結果に応じたフィードバックを生成する。"""
        import time

        # 採点結果に応じてプロンプトと入力を切り替え
        if is_all_correct:
            system_prompt = self.SYSTEM_PROMPT_CORRECT
            prompt = f"""以下は、読み手本人が書いた手書きノートから抽出した構造化データです。
全問正解です。具体的な数式を引用しながら称賛と発展的な問いを生成してください。

{feedback_context}"""
        else:
            system_prompt = self.SYSTEM_PROMPT_INCORRECT
            # 不正解問題の詳細を構造化して渡す
            incorrect_detail = ""
            if incorrect_problems:
                incorrect_detail = "\n【不正解の詳細】\n"
                for i, p in enumerate(incorrect_problems, 1):
                    incorrect_detail += f"問題{i}: {p.get('question', '')}\n"
                    incorrect_detail += f"  誤りのコメント: {p.get('comment', '')}\n"
                    if p.get('incorrect_steps'):
                        incorrect_detail += f"  間違えたステップ: {', '.join(p['incorrect_steps'])}\n"
                    if p.get('correct_steps'):
                        incorrect_detail += f"  正しかったステップ: {', '.join(p['correct_steps'])}\n"

            prompt = f"""以下は、読み手本人が書いた手書きノートから抽出した構造化データです。
不正解の問題があります。具体的な数式を引用しながら足場がけフィードバックを生成してください。

{feedback_context}
{incorrect_detail}"""

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0.7,
                "num_predict": 768,
            },
        }

        url = f"{self.base_url}/api/chat"
        start = time.monotonic()

        try:
            response = httpx.post(url, json=payload, timeout=self.timeout)
        except httpx.HTTPError as exc:
            _log_ollama_timing("feedback", start, None, 768, status="error")
            raise OllamaClientError(f"Ollamaへのリクエストに失敗しました: {exc}") from exc

        if response.status_code != 200:
            _log_ollama_timing("feedback", start, None, 768, status=f"http{response.status_code}")
            raise OllamaClientError(
                f"Ollamaがエラーを返しました (status {response.status_code}): {response.text[:300]}"
            )

        try:
            data = response.json()
            feedback = drop_learner_label(data["message"]["content"].strip()) or ""
        except (KeyError, ValueError) as exc:
            raise OllamaClientError(f"Ollamaのレスポンス解析に失敗しました: {exc}") from exc

        _log_ollama_timing("feedback", start, data, 768)
        inference_seconds = time.monotonic() - start
        return FeedbackResult(feedback=feedback, inference_seconds=inference_seconds)

    # ---- 計算で×と決まった問題の、理由(ヒント)を作る ----
    WRONG_ANSWER_HINT_SYSTEM_PROMPT = """You are a mathematics tutor writing a short hint for a student whose final answer was judged WRONG by an exact computer check (the judgment is certain; do not question it).

You receive: the problem, the writer's final line, and either FACTS verified by the computer (how the answer differs, e.g. "2 times the correct answer") or the CORRECT ANSWER (secret, for your reference only).

TASK:
1. Silently compare the writer's final answer with the correct answer and find HOW they differ
   (e.g. off by a constant factor such as 2 or 1/2, wrong sign, a missing or extra term, wrong bounds, a missing coefficient from substitution such as du = 2x dx).
2. Write ONE hint that tells the writer WHERE to look, quoting the writer's own expression.

STRICT RULES:
- Japanese only. 60-110 characters. Plain text only (LaTeX inside $...$ is allowed).
- NEVER write the correct answer, nor any expression equal to it. Saying how it differs (e.g. "値が2倍になっています") is allowed.
- Be specific to THIS problem. Generic phrases alone ("計算を見直しましょう", "途中を確認しましょう") are FORBIDDEN.
- Output ONLY the hint sentence(s). No labels, no reasoning, no quotes.""" + ADDRESS_RULE

    def make_wrong_answer_hint(self, question: str, final_step: str, reference: str | None,
                               facts: list[str] | None = None, strict: bool = False) -> str | None:
        """計算で×と決まった問題の理由を、AIに書かせる。○×は変えない。作れなければ None(呼び出し側は固定の文のまま)。
        facts(書いた答えと正しい答えの関係)が分かるときは、reference を渡さない(書き写されるのを防ぐ)。
        strict=True は、前の回で正しい答えを書いてしまったときの作り直し。"""
        parts = [f"【問題】\n{question}", f"【ノートの最後の行(書いた本人の答え)】\n{final_step}"]
        if facts:
            parts.append("【計算で確かめた事実(確実)】\n" + "\n".join(f"- {f}" for f in facts))
        if reference:
            parts.append(f"【正しい答え(参考。ヒントに書いてはいけない)】\n{reference}")
        ask = "この答えがどこで正しい答えとずれているかを考え、どこを見直せばよいかが分かるヒントを1つ書いてください。"
        if facts:
            ask += "事実にある関係(何倍か、符号など)は、そのまま伝えてかまいません。"
        if strict:
            ask += ("\n注意: 前に書いたヒントには、正しい答え(またはそれと同じ値の式)が含まれていました。"
                    "正しい値や、答えを何倍かした式は、絶対に書かないでください。ずれ方と、見直す場所だけを書いてください。")
        prompt = "\n\n".join(parts) + "\n\n" + ask
        return self._short_hint(self.WRONG_ANSWER_HINT_SYSTEM_PROMPT, prompt, "wrong_answer_hint")

    # ---- 計算で×と決まった行の、指摘を作る ----
    WRONG_STEP_HINT_SYSTEM_PROMPT = """You are a mathematics tutor. An exact computer check found that ONE line of a handwritten solution is WRONG (the judgment is certain; do not question it).

You receive: the problem, the previous line, the wrong line, which part of the line does not match, and FACTS that the computer verified (for example "the right side is 2 times the left side", "the integration variable was changed").

TASK: Write ONE short comment that tells the writer WHERE in this line the mistake is and WHAT to check, using the facts.
- Quote the writer's own expression from this line.
- If a fact says the value is k times or has the opposite sign, say so plainly.
- If a substitution (change of variable) is involved, point to the relation between the differentials (e.g. du and dx).

STRICT RULES:
- Japanese only. 50-110 characters. Plain text only (LaTeX inside $...$ is allowed).
- NEVER write the corrected line or the correct value.
- Generic phrases alone ("計算を見直しましょう", "前後の式と一致しません") are FORBIDDEN. Be specific to this line.
- Output ONLY the comment. No labels, no reasoning, no quotes.""" + ADDRESS_RULE

    def make_wrong_step_hint(self, question: str, prev_line: str, line: str, facts: list[str]) -> str | None:
        """計算で×と決まった行の指摘を、AIに書かせる。○×は変えない。作れなければ None(固定の文のまま)。"""
        facts_text = "\n".join(f"- {f}" for f in facts) if facts else "- (計算で分かった追加の事実はありません。式の形から考えてください)"
        prompt = f"""【問題】
{question}

【直前の行】
{prev_line or "(なし。この行が最初の行)"}

【×になった行】
{line}

【計算で確かめた事実(確実)】
{facts_text}

この行のどこを見直せばよいかが分かる指摘を1つ書いてください。"""
        return self._short_hint(self.WRONG_STEP_HINT_SYSTEM_PROMPT, prompt, "wrong_step_hint")

    def _short_hint(self, system_prompt: str, prompt: str, label: str) -> str | None:
        """短いヒントを1つ作る共通の処理。空・日本語でないときは None。"""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2, "num_predict": 256},
        }
        start = time.monotonic()
        try:
            response = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
        except httpx.HTTPError as exc:
            _log_ollama_timing(label, start, None, 256, status="error")
            raise OllamaClientError(f"Ollamaへのリクエストに失敗しました: {exc}") from exc
        if response.status_code != 200:
            _log_ollama_timing(label, start, None, 256, status=f"http{response.status_code}")
            raise OllamaClientError(f"Ollamaがエラーを返しました (status {response.status_code}): {response.text[:300]}")
        try:
            data = response.json()
            text = data["message"]["content"]
        except (KeyError, ValueError) as exc:
            raise OllamaClientError(f"Ollamaのレスポンス解析に失敗しました: {exc}") from exc
        _log_ollama_timing(label, start, data, 256)

        # 考えた過程(<think>…</think>)や、見出し・かぎかっこを外す
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        text = re.sub(r"^(?:ヒント|指摘|コメント|Hint)\s*[:：]\s*", "", text).strip().strip("「」\"")
        text = drop_learner_label(text) or ""
        if not text or not re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", text):
            return None
        if len(text) > 300:
            text = text[:300].rsplit("。", 1)[0] + "。"
        return text

    @staticmethod
    def _safe_parse_json_list(content: str) -> list:
        """
        LaTeXを含むJSON配列を安全にパースする。
        Step1: 正規のJSONパースを試みる
        Step2: \エスケープを修正してパースを試みる
        Step3: 正規表現でindex/tag/textを直接抽出する
        """
        json_match = re.search(r'\[[\s\S]*\]', content)
        if not json_match:
            raise OllamaClientError("JSONが見つかりませんでした")

        json_str = json_match.group()

        # Step1: そのままパースを試みる
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            pass

        # Step2: \エスケープを修正してパースを試みる
        try:
            fixed = ""
            i = 0
            while i < len(json_str):
                if json_str[i] == '\\' and i + 1 < len(json_str):
                    next_char = json_str[i + 1]
                    if next_char in '"\\\/bfnrtu':
                        fixed += json_str[i] + next_char
                        i += 2
                    else:
                        fixed += '\\\\'
                        i += 1
                else:
                    fixed += json_str[i]
                    i += 1
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

        # Step3: 正規表現でindex/tag/textを直接抽出する
        results = []
        pattern = re.compile(
            r'"index"\s*:\s*(\d+).*?"tag"\s*:\s*"(\w+)"',
            re.DOTALL
        )
        for m in pattern.finditer(json_str):
            results.append({
                "index": int(m.group(1)),
                "tag": m.group(2),
                "text": "",
            })

        if results:
            logger.warning("JSONパース失敗のためフォールバック抽出: %d件", len(results))
            return results

        raise OllamaClientError("JSONの解析に完全に失敗しました")

    @staticmethod
    def _safe_parse_json_dict(content: str) -> dict:
        """
        LaTeXを含むJSON辞書を安全にパースする。
        """
        json_match = re.search(r'\{[\s\S]*\}', content)
        if not json_match:
            raise OllamaClientError("JSONが見つかりませんでした")

        json_str = json_match.group()

        # Step1: そのままパースを試みる
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            pass

        # Step2: \エスケープを修正してパースを試みる
        try:
            fixed = ""
            i = 0
            while i < len(json_str):
                if json_str[i] == '\\' and i + 1 < len(json_str):
                    next_char = json_str[i + 1]
                    if next_char in '"\\\/bfnrtu':
                        fixed += json_str[i] + next_char
                        i += 2
                    else:
                        fixed += '\\\\'
                        i += 1
                else:
                    fixed += json_str[i]
                    i += 1
            return json.loads(fixed)
        except json.JSONDecodeError:
            pass

        raise OllamaClientError("JSONの解析に失敗しました")

    def _call_ollama_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        num_predict: int = 1024,
        label: str = "json_list",
    ) -> list:
        """OllamaにリクエストしてJSONリストを返す共通メソッド"""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "think": False,
            "options": {
                "temperature": temperature,
                "num_predict": num_predict,
            },
        }

        url = f"{self.base_url}/api/chat"
        started = time.monotonic()

        try:
            response = httpx.post(url, json=payload, timeout=self.timeout)
        except httpx.HTTPError as exc:
            _log_ollama_timing(label, started, None, num_predict, status="error")
            raise OllamaClientError(f"Ollamaへのリクエストに失敗しました: {exc}") from exc

        if response.status_code != 200:
            _log_ollama_timing(label, started, None, num_predict, status=f"http{response.status_code}")
            raise OllamaClientError(
                f"Ollamaがエラーを返しました (status {response.status_code}): {response.text[:300]}"
            )

        try:
            data = response.json()
            _log_ollama_timing(label, started, data, num_predict)
            content = data["message"]["content"].strip()
            return self._safe_parse_json_list(content)
        except (KeyError, ValueError) as exc:
            raise OllamaClientError(f"レスポンス解析に失敗しました: {exc}") from exc

    def _call_ollama_json_dict(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        label: str = "json_dict",
    ) -> dict:
        """OllamaにリクエストしてJSON辞書を返す"""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "think": False,
            "options": {
                "temperature": temperature,
                "num_predict": 256,
            },
        }

        url = f"{self.base_url}/api/chat"
        started = time.monotonic()

        try:
            response = httpx.post(url, json=payload, timeout=self.timeout)
        except httpx.HTTPError as exc:
            _log_ollama_timing(label, started, None, 256, status="error")
            raise OllamaClientError(f"Ollamaへのリクエストに失敗しました: {exc}") from exc

        if response.status_code != 200:
            _log_ollama_timing(label, started, None, 256, status=f"http{response.status_code}")
            raise OllamaClientError(
                f"Ollamaがエラーを返しました (status {response.status_code}): {response.text[:300]}"
            )

        try:
            data = response.json()
            _log_ollama_timing(label, started, data, 256)
            content = data["message"]["content"].strip()
            return self._safe_parse_json_dict(content)
        except (KeyError, ValueError) as exc:
            raise OllamaClientError(f"レスポンス解析に失敗しました: {exc}") from exc

    def translate_to_expression(self, variables: list[str], question_text: str) -> str:
        """問題文を、与えられた変数名を使ったsympy式(文字列)に翻訳させる。
        計算そのものはさせず、どの演算を組み立てるかだけを翻訳させる。"""
        var_list = ", ".join(variables)
        user_prompt = f"与えられた変数: {var_list}\n質問: {question_text}"

        result = self._call_ollama_json_dict(
            self.TRANSLATE_EXPRESSION_SYSTEM_PROMPT,
            user_prompt,
            temperature=0.0,
            label="translate_expression",
        )
        expression = result.get("expression")
        if not expression or not isinstance(expression, str):
            raise OllamaClientError("翻訳結果にexpressionが含まれていません")
        return expression

    def classify_problem_units(
        self,
        problem_groups: list[dict],
        available_unit_tags: list[str],
    ) -> list[dict]:
        """複数の問題をまとめて1回のAI呼び出しで、それぞれの単元タグを判定する。
        ページ全体の単元判定(classify_tags)とは別に、
        問題ごとの決定的検証プラグイン選択のために使う軽量な分類。"""
        if not problem_groups:
            return []

        problems_text = "\n".join(
            f"【question_index={pg['question_index']}】{pg['question_text']}"
            for pg in problem_groups
        )
        unit_tags_str = "\n".join(f"- {tag}" for tag in available_unit_tags)
        question_index_list = [pg["question_index"] for pg in problem_groups]

        prompt = f"""以下の各問題を分類してください。

{problems_text}

【選択可能な単元タグ一覧(この中から必ず1つ選んでください)】
{unit_tags_str}

重要: 対象の問題は合計{len(problem_groups)}件です。
question_indexの一覧: {question_index_list}
この{len(question_index_list)}件それぞれについて、必ず1つずつ、過不足なく単元タグを返してください。"""

        return self._call_ollama_json(
            self.CLASSIFY_PROBLEM_UNITS_SYSTEM_PROMPT,
            prompt,
            temperature=0.0,
            num_predict=1024,
            label="classify_problem_units",
        )

    def classify_error_tags(
        self,
        feedback_context: str,
        problem_evaluations: list[dict],
    ) -> dict:
        """不正解の問題のコメントから、ミスタグのみを分類する。
        単元タグは問題ごとの分類(classify_problem_units)から集約するため、
        ここではミスタグだけを対象にする。"""
        incorrect = [
            p for p in problem_evaluations
            if not p.get("is_correct", True)
        ]
        incorrect_comments = "\n".join(
            f"- {p.get('comment', '')}" for p in incorrect if p.get("comment")
        )
        error_tags_str = "\n".join(f"- {tag}" for tag in self.ERROR_TAGS)

        prompt = f"""以下のノートを分析してミスタグを分類してください。

【ノート内容】
{feedback_context}

【不正解の問題のコメント】
{incorrect_comments if incorrect_comments else "なし(全問正解)"}

【選択可能なミスタグ一覧(この中から必ず選んでください)】
{error_tags_str}

ミスタグをJSONで返してください。"""

        try:
            return self._call_ollama_json_dict(
                self.CLASSIFY_ERROR_TAGS_SYSTEM_PROMPT,
                prompt,
                temperature=0.0,
                label="classify_error_tags",
            )
        except OllamaClientError:
            return {"error_tags": []}

    def evaluate_solutions(
        self,
        solutions: list[dict],
    ) -> list[dict]:
        """solutionブロックごとにステップ単位の正誤判定を行う。
        
        各solutionには以下のキーが必要:
          - block_index: int
          - question_number: int
          - question_text: str
          - text: str  （評価対象ステップ）
          - previous_steps: list[str]  （直前までのステップ一覧）
        """
        if not solutions:
            return []

        problems_text = ""
        for s in solutions:
            problems_text += f"【問題{s['question_number']}】{s['question_text']}\n"
            if s.get("previous_steps"):
                problems_text += "【前のステップ】\n"
                for j, step in enumerate(s["previous_steps"], 1):
                    problems_text += f"  ステップ{j}: {step}\n"
            else:
                problems_text += "【前のステップ】なし（最初のステップ）\n"
            problems_text += f"【評価対象ステップ】{s['text']}\n"
            problems_text += f"block_index: {s['block_index']}\n\n"

        index_map = "\n".join(
            f"問題{s['question_number']}: block_index={s['block_index']}"
            for s in solutions
        )
        block_index_list = [s["block_index"] for s in solutions]

        prompt = f"""以下の各ステップについて、前のステップからの変形が数学的に正しいか厳密に評価してください。
前のステップが存在する場合は、必ずその変形の正しさを基準に評価してください。

{problems_text}
各ステップの正誤をJSONで返してください。
commentフィールドは必ず日本語で記述してください。英語は使わないでください。
commentはノートを書いた本人がそのまま読みます。主語を省いて書き、「学生」「生徒」「あなた」と呼ばないでください。
間違いの場合は、どの変形がなぜ間違っているかを具体的に説明してください。
block_indexは以下の対応表を使用してください：
{index_map}

重要: 評価対象のステップは合計{len(solutions)}件です。
block_indexの一覧: {block_index_list}
この{len(block_index_list)}件それぞれについて、必ず1回ずつ、過不足なく評価を返してください。
同じblock_indexを2回評価したり、このリストに無いblock_indexを作り出したりしないでください。
出力するJSON配列の要素数は、必ず{len(solutions)}個になるようにしてください。"""

        return _drop_label_in_comments(self._call_ollama_json(
            self.SOLUTION_EVAL_SYSTEM_PROMPT,
            prompt,
            temperature=0.0,
            num_predict=2048,
            label="evaluate_solutions",
        ))

    def evaluate_problems(
        self,
        problem_groups: list[dict],
    ) -> list[dict]:
        """問題ごとに解答の完結性と正確性を評価する。"""
        if not problem_groups:
            return []

        problems_text = ""
        for group in problem_groups:
            problems_text += f"\n【問題 question_index={group['question_index']}】\n"
            problems_text += f"{group['question_text']}\n"
            problems_text += "【解答ステップ】\n"
            for step in group["solution_steps"]:
                problems_text += f"  {step}\n"
            problems_text += f"【最終答え】{group['solution_steps'][-1] if group['solution_steps'] else 'なし'}\n"

        question_index_list = [group["question_index"] for group in problem_groups]

        prompt = f"""以下の問題と解答を評価してください。
各問題に対して、最終答えが正しいかを判定してください。
commentフィールドは必ず日本語で記述してください。英語は使わないでください。
commentはノートを書いた本人がそのまま読みます。主語を省いて書き、「学生」「生徒」「あなた」と呼ばないでください。

{problems_text}

各問題の評価をJSONで返してください。

重要: 評価対象の問題は合計{len(problem_groups)}件です。
question_indexの一覧: {question_index_list}
この{len(question_index_list)}件それぞれについて、必ず1回ずつ、過不足なく評価を返してください。
同じquestion_indexを2回評価したり、このリストに無いquestion_indexを作り出したりしないでください。
出力するJSON配列の要素数は、必ず{len(problem_groups)}個になるようにしてください。"""

        return _drop_label_in_comments(self._call_ollama_json(
            self.PROBLEM_EVAL_SYSTEM_PROMPT,
            prompt,
            temperature=0.0,
            num_predict=2048,
            label="evaluate_problems",
        ))

    @staticmethod
    def _strip_latex_commands(text: str) -> str:
        """タグ分類用にLaTeXコマンドだけ除去して数値・記号は残す"""
        # \mathbf{a} → a
        # (中身に「{」を含めない。含めると、閉じない「\a{」が続いたとき、時間が文字数の2乗に増える)
        text = re.sub(r'\\[a-zA-Z]+\{([^{}]*)\}', r'\1', text)
        # \cdot → ・
        text = re.sub(r'\\cdot', '・', text)
        # \ne → ≠
        text = re.sub(r'\\ne', '≠', text)
        # \ln → ln
        text = re.sub(r'\\ln', 'ln', text)
        # その他の\commandは除去
        text = re.sub(r'\\[a-zA-Z]+', '', text)
        # $は残す（文脈のため）
        return text.strip()

    def classify_blocks(self, blocks: list[dict]) -> list[dict]:
        """
        VLMが出力したテキストブロックをOllamaで7タグに分類する。

        Args:
            blocks: [{"index": int, "text": str}] のリスト

        Returns:
            [{"index": int, "tag": str, "text": str}] のリスト
        """
        if not blocks:
            return []

        blocks_text = "\n".join(
            f"[{b['index']}] {self._strip_latex_commands(b['text'])}" for b in blocks
        )

        prompt = f"""以下のテキストブロックを分類してください。

{blocks_text}

各ブロックのタグをJSONで返してください。"""

        with_text = os.environ.get("NOTEVLM_CLASSIFY_WITH_TEXT") == "1"
        try:
            return self._call_ollama_json(
                self._CLASSIFY_BLOCKS_WITH_TEXT if with_text else self.CLASSIFY_BLOCKS_SYSTEM_PROMPT,
                prompt,
                temperature=0.0,
                num_predict=2048,
                label="classify_blocks_with_text" if with_text else "classify_blocks",
            )
        except OllamaClientError as exc:
            logger.warning("ブロック分類に失敗しました: %s", exc)
            return []

    def classify_tags(
        self,
        feedback_context: str,
        problem_evaluations: list[dict],
        available_unit_tags: list[str],
    ) -> dict:
        """ノートの内容から単元タグとミスタグを分類する。"""
        incorrect = [
            p for p in problem_evaluations
            if not p.get("is_correct", True)
        ]
        incorrect_comments = "\n".join(
            f"- {p.get('comment', '')}" for p in incorrect if p.get("comment")
        )

        unit_tags_str = "\n".join(f"- {tag}" for tag in available_unit_tags)
        error_tags_str = "\n".join(f"- {tag}" for tag in self.ERROR_TAGS)

        prompt = f"""以下のノートを分析してタグを分類してください。

【ノート内容】
{feedback_context}

【不正解の問題のコメント】
{incorrect_comments if incorrect_comments else "なし（全問正解）"}

【選択可能な単元タグ一覧（この中から必ず選んでください）】
{unit_tags_str}

【選択可能なミスタグ一覧（この中から必ず選んでください）】
{error_tags_str}

単元タグとミスタグをJSONで返してください。
単元タグは必ず上記のリストの中から選んでください。
ミスタグは必ず上記のリストの中から選んでください。"""

        try:
            return self._call_ollama_json_dict(
                self.CLASSIFY_TAGS_SYSTEM_PROMPT,
                prompt,
                temperature=0.0,
                label="classify_tags",
            )
        except OllamaClientError:
            return {"unit_tags": [], "error_tags": []}


def get_ollama_client(base_url: str, model: str) -> OllamaClient:
    """OllamaClientのインスタンスを返す"""
    return OllamaClient(base_url=base_url, model=model)