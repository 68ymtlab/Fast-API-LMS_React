"""
決定的検証(deterministic verification)モジュール。

設計:
  - 各ジャンル(行列、ベクトル等)は独立した VerifierPlugin として実装する。
    新しいジャンルを追加する際、既存プラグインのコードには一切触れない。
  - どのプラグインを使うかは、問題文の文字列一致ではなく、
    「問題ごとの単元タグ」を基準にルーティングする。
    単元タグは ollama.classify_problem_units() でまとめて1回のAI呼び出しで
    判定し、reconcile_by_index で整合性を確認する。
  - プラグインが対応できない、または検証に失敗した問題は、
    呼び出し側(files.py)が既存のAI評価(evaluate_problems)にフォールバックする。

現時点で実装済みのプラグイン: MatrixVerifier(行列演算)のみ。
"""
from __future__ import annotations

import logging
import re
import threading
import time

import sympy as sp

from ..ollama_client import OllamaClient, OllamaClientError
from .reconcile import reconcile_by_index
from .safe_expr import UnsafeExpression, safe_eval_matrix_expr, safe_sympify, simplify_limited

logger = logging.getLogger(__name__)


# ============================================================
# 共通ユーティリティ
# ============================================================

# 行列の成分として、そのまま有理数にしてよい数の形(桁数も制限する)。
# float() で判定すると、"1e999999" のような文字列も数として通り、sp.Rational が巨大な整数を作り続けて止まる
_PLAIN_NUMBER = re.compile(r"[+-]?\d{1,30}(?:\.\d{1,30})?")


def _is_number(text: str) -> bool:
    return bool(_PLAIN_NUMBER.fullmatch(text.strip()))


# ============================================================
# プラグインの基底クラス
# ============================================================

class VerifierPlugin:
    """決定的検証プラグインの基底クラス。

    unit_names: このプラグインが担当する単元タグの一覧。
                classify_problem_units が返す単元タグと一致すれば、
                このプラグインの verify() が呼ばれる。
    """
    unit_names: list[str] = []

    def verify(self, problem_group: dict, ollama: OllamaClient) -> dict | None:
        """決定的に検証できた場合は評価結果の辞書を返す。
        対応できない場合は None を返し、AI評価にフォールバックさせる。"""
        raise NotImplementedError


# ============================================================
# 行列プラグイン
# ============================================================

class MatrixVerifier(VerifierPlugin):
    unit_names = [
        "行列", "行列演算", "行列の演算", "逆行列", "行列式",
        "固有値", "固有値・固有ベクトル", "1次変換", "連立1次方程式",
    ]

    @staticmethod
    def _parse_pmatrix_blocks(text: str) -> list[sp.Matrix]:
        pattern = re.compile(r'\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}', re.DOTALL)
        matrices = []
        for m in pattern.finditer(text):
            rows = [row.strip() for row in m.group(1).split('\\\\') if row.strip()]
            parsed_rows = []
            for row in rows:
                cells = [c.strip() for c in row.split('&') if c.strip() != ""]
                try:
                    parsed_rows.append(
                        [sp.Rational(c) if _is_number(c) else safe_sympify(c) for c in cells]
                    )
                except Exception:
                    return []
            matrices.append(sp.Matrix(parsed_rows))
        return matrices

    def _extract_matrix_definitions(self, question_text: str) -> dict[str, sp.Matrix]:
        var_pattern = re.compile(r'(?<![A-Za-z0-9])([A-Z])\s*=')
        var_positions = [(m.group(1), m.start()) for m in var_pattern.finditer(question_text)]

        mat_pattern = re.compile(r'\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}', re.DOTALL)
        mat_positions = [(m.start(), m.group(0)) for m in mat_pattern.finditer(question_text)]

        definitions: dict[str, sp.Matrix] = {}
        for var, pos in var_positions:
            candidates = [mp for mp in mat_positions if mp[0] > pos]
            if not candidates:
                continue
            _, mat_text = min(candidates, key=lambda item: item[0])
            parsed = self._parse_pmatrix_blocks(mat_text)
            if parsed:
                definitions[var] = parsed[0]
        return definitions

    _PM_RE = re.compile(r"\\begin\{pmatrix\}.*?\\end\{pmatrix\}", re.DOTALL)

    def _parse_student_matrix_answer(self, solution_steps: list[str]) -> sp.Matrix | None:
        """学生の最後の行列の答えを読む。「\\frac{1}{5}(行列)」のように行列の前に係数があるときは、
        その係数を掛ける(無視すると、正しい答えを×にしてしまう)。
        行列のまわりに読めないものがあるときは、決めつけず None(=AIに回す)を返す。"""
        for step in reversed(solution_steps):
            rhs = step.split("=")[-1] if "=" in step else step
            rhs = rhs.strip().strip("$").strip()
            found = list(self._PM_RE.finditer(rhs))
            if not found:
                continue                      # この行に行列は無い → 前の行を見る
            if len(found) != 1:
                return None                   # 行列が2つ以上(積の途中など)は、答えとして決めつけない
            m = found[0]
            if rhs[m.end():].strip():
                return None                   # 行列のあとに何か続く
            parsed = self._parse_pmatrix_blocks(m.group(0))
            if not parsed:
                return None
            prefix = re.sub(r"(?:\\cdot|\\times|[*・×])\s*$", "", rhs[:m.start()].strip()).strip()
            if not prefix:
                return parsed[0]
            from .math_check import latex_to_expr
            coef = latex_to_expr(prefix)
            if coef is None or coef.free_symbols:
                return None                   # 係数が読めない
            return coef * parsed[0]
        return None

    def verify(self, problem_group: dict, ollama: OllamaClient) -> dict | None:
        """_verify_impl に計時ログを付けただけの入口(中身と戻り値は同じ)。
        seconds にはAIによる式の翻訳(ollama:translate_expression)の時間も含まれる。"""
        t0 = time.monotonic()
        result = self._verify_impl(problem_group, ollama)
        logging.getLogger("notevlm.timing").info(
            "[TIMING] stage=verify:matrix thread=%s seconds=%.2f q=%s decided=%s",
            threading.current_thread().name, time.monotonic() - t0,
            problem_group.get("question_index"), result is not None,
        )
        return result

    def _verify_impl(self, problem_group: dict, ollama: OllamaClient) -> dict | None:
        question_text = problem_group.get("question_text", "")
        solution_steps = problem_group.get("solution_steps", [])
        question_index = problem_group.get("question_index")

        if "\\begin{pmatrix}" not in question_text:
            return None

        definitions = self._extract_matrix_definitions(question_text)
        if not definitions:
            return None

        try:
            expression_str = ollama.translate_to_expression(
                variables=list(definitions.keys()),
                question_text=question_text,
            )
        except OllamaClientError as exc:
            logger.warning("MatrixVerifier: 翻訳に失敗したためフォールバックします: %s", exc)
            return None

        # AI が書いた式は、eval せずに、許した操作だけを実行して計算する(safe_expr.py)
        try:
            correct_answer = safe_eval_matrix_expr(expression_str, dict(definitions))
        except Exception as exc:
            # 式(AIが学生の解答から作ったもの)は個人の答案に近いため、ログには出さない
            logger.warning("MatrixVerifier: 式の実行に失敗したためフォールバックします: %s", exc)
            return None

        student_answer = self._parse_student_matrix_answer(solution_steps)
        if student_answer is None:
            logger.warning("MatrixVerifier: 学生の解答をパースできなかったためフォールバックします")
            return None

        try:
            correct_matrix = sp.Matrix(correct_answer)
            if correct_matrix.shape != student_answer.shape or correct_matrix.shape[0] * correct_matrix.shape[1] > 36:
                logger.warning("MatrixVerifier: 行列の大きさが対象外のためフォールバックします")
                return None
            diff = simplify_limited(correct_matrix - student_answer)
            if diff is None:
                logger.warning("MatrixVerifier: 計算が時間内に終わらなかったためフォールバックします")
                return None
            is_correct = bool(diff.is_zero_matrix)
        except Exception as exc:
            logger.warning("MatrixVerifier: 比較に失敗したためフォールバックします: %s", exc)
            return None

        # 式・正解・学生の解答は、ログに出さない(学生の答案の中身にあたる)
        logger.warning("決定的検証(行列)で判定しました: q%s, 結果=%s", question_index, is_correct)

        return {
            "question_index": question_index,
            "is_complete": True,
            "is_correct": is_correct,
            "comment": None if is_correct else "計算結果が正しくありません。行列演算をもう一度確認してみましょう。",
            "verification_method": "deterministic",
            "_ref": sp.latex(correct_matrix),   # ×のときのヒント作りに使う正しい答え(evaluate_blocks が取り除く)
        }


# ============================================================
# プラグイン登録
# ============================================================
VERIFIERS: list[VerifierPlugin] = [
    MatrixVerifier(),
]


def _get_verifier_for_unit(unit: str | None) -> VerifierPlugin | None:
    if unit is None:
        return None
    for verifier in VERIFIERS:
        if unit in verifier.unit_names:
            return verifier
    return None


# ============================================================
# 呼び出し側から使うエントリーポイント
# ============================================================

def verify_problems(
    problem_groups: list[dict],
    ollama: OllamaClient,
    available_unit_tags: list[str],
) -> tuple[dict[int, dict], list[dict], dict[int, str]]:
    """
    問題群に対して、単元判定 → プラグインルーティング → 決定的検証、を行う。

    Returns:
        deterministic_results: {question_index: 評価結果} 決定的に判定できたもの
        remaining_groups: 決定的検証できず、AI評価にフォールバックすべき問題群
        unit_assignments: {question_index: 単元タグ} 判定された単元(集約用)
    """
    if not problem_groups:
        return {}, [], {}

    if not available_unit_tags:
        # 単元タグが与えられていない場合は判定しようがないので全てフォールバック
        logger.warning(
            "決定的検証: available_unit_tagsが空のため、単元判定をスキップし"
            "全%d件をAI評価にフォールバックします。"
            "payload.available_unit_tagsがリクエストに含まれているか確認してください。",
            len(problem_groups),
        )
        return {}, list(problem_groups), {}

    try:
        raw_units = ollama.classify_problem_units(problem_groups, available_unit_tags)
        expected_indices = [pg["question_index"] for pg in problem_groups]
        raw_units = reconcile_by_index(raw_units, "question_index", expected_indices)
    except OllamaClientError as exc:
        logger.warning("問題単位の単元判定に失敗しました。全問AI評価にフォールバックします: %s", exc)
        return {}, list(problem_groups), {}

    unit_by_index: dict[int, str | None] = {
        item["question_index"]: item.get("unit") for item in raw_units
    }

    deterministic_results: dict[int, dict] = {}
    remaining_groups: list[dict] = []

    for pg in problem_groups:
        idx = pg["question_index"]
        unit = unit_by_index.get(idx)
        verifier = _get_verifier_for_unit(unit)

        if verifier is None:
            remaining_groups.append(pg)
            continue

        result = verifier.verify(pg, ollama)
        if result is None:
            remaining_groups.append(pg)
        else:
            deterministic_results[idx] = result

    unit_assignments = {
        idx: unit for idx, unit in unit_by_index.items() if unit is not None
    }

    return deterministic_results, remaining_groups, unit_assignments