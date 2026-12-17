from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Literal

logger = logging.getLogger(__name__)

# 10タグ定義
TAG_NAMES = Literal[
    "header_info",
    "main_question",
    "sub_question",
    "qa_pair",
    "question",
    "solution",
    "memo",
    "scratchpad",
    "visuals",
    "self_correction",
]


@dataclass
class ParsedBlock:
    """1つのタグブロックを表すデータクラス"""
    tag: str
    text: str
    box: tuple[int, int, int, int] | None  # (ymin, xmin, ymax, xmax)
    reading_order: int | None = None        # VLM出力の読み順インデックス（0始まり）


# ---------------------------------------------------------------------------
# ソートロジック
# ---------------------------------------------------------------------------

def _detect_columns(
    blocks: list[ParsedBlock],
    image_width: int | None,
    gap_ratio: float = 0.05,
) -> tuple[list[list[ParsedBlock]], list[ParsedBlock]]:
    """xmin 値でブロックをクラスタリングして列を検出する。

    Args:
        blocks: ParsedBlock のリスト。box = (ymin, xmin, ymax, xmax)。
        image_width: 元画像の幅（px）。None の場合は xmax 最大値で代用。
        gap_ratio: 列間の最小ギャップ（ページ全幅に対する比率）。

    Returns:
        columns: 左→右順の列リスト。各列は ymin 昇順にソート済み。
        wide_blocks: 全幅ブロック（header_info 等）のリスト。
    """
    if not blocks:
        return [], []

    # ページ全幅を xmax の最大値から推定（image_width は参考値として使わない）
    # 理由: image_width は元画像ピクセル幅だが、box 座標も同スケールなので
    # ページ内の実際の記述領域幅を xmax 最大値で見る方が安定する。
    xmax_values = [b.box[3] for b in blocks if b.box]
    page_width = max(xmax_values) if xmax_values else (image_width or 1)
    if page_width == 0:
        page_width = image_width or 1

    min_gap = page_width * gap_ratio
    wide_threshold = page_width * 0.6

    # ① 全幅ブロックと通常ブロックを分離
    wide_blocks: list[ParsedBlock] = []
    narrow_blocks: list[ParsedBlock] = []
    for b in blocks:
        if not b.box:
            wide_blocks.append(b)
            continue
        ymin, xmin, ymax, xmax = b.box
        if (xmax - xmin) >= wide_threshold:
            wide_blocks.append(b)
        else:
            narrow_blocks.append(b)

    if not narrow_blocks:
        return [], wide_blocks

    # ② xmin でソートして列境界を検出
    sorted_by_x = sorted(narrow_blocks, key=lambda b: b.box[1] if b.box else 0)

    columns: list[list[ParsedBlock]] = []
    current_col: list[ParsedBlock] = [sorted_by_x[0]]
    current_col_max_xmin = sorted_by_x[0].box[1]

    for b in sorted_by_x[1:]:
        xmin = b.box[1]
        if xmin - current_col_max_xmin >= min_gap:
            columns.append(current_col)
            current_col = [b]
            current_col_max_xmin = xmin
        else:
            current_col.append(b)
            current_col_max_xmin = max(current_col_max_xmin, xmin)

    columns.append(current_col)

    # ③ 各列内を ymin でソート
    for col in columns:
        col.sort(key=lambda b: b.box[0] if b.box else 0)

    return columns, wide_blocks


def _sort_by_reading_order(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    """reading_order でソートする。全ブロックに値が揃っている前提で呼ぶ。"""
    return sorted(blocks, key=lambda b: b.reading_order)


def _sort_by_columns(
    blocks: list[ParsedBlock],
    image_width: int | None,
) -> list[ParsedBlock]:
    """xmin クラスタリングによる列検出ソート。

    順序: 全幅ブロック（ymin 昇順）→ 列0 → 列1 → ...
    1列ノートでは従来の ymin ソートと同一結果になる。
    """
    columns, wide_blocks = _detect_columns(blocks, image_width)
    wide_sorted = sorted(wide_blocks, key=lambda b: b.box[0] if b.box else 0)
    result: list[ParsedBlock] = list(wide_sorted)
    for col in columns:
        result.extend(col)
    return result


def _has_full_reading_order(blocks: list[ParsedBlock]) -> bool:
    """全ブロックに reading_order が揃っており、重複がないか検証する。"""
    orders = [b.reading_order for b in blocks]
    if any(o is None for o in orders):
        return False
    if len(orders) != len(set(orders)):
        return False
    return True


def sort_blocks(
    blocks: list[ParsedBlock],
    image_width: int | None = None,
) -> list[ParsedBlock]:
    """reading_order とクラスタリングの両方を常に実行し、最終的な順序を返す。

    両方を常に計算することで：
    - reading_order が完全な場合はそちらを採用（VLM の意図を尊重）
    - 欠損・重複がある場合はクラスタリング結果にフォールバック
    - 両結果の差分をログに残すことで VLM 精度の継続的な検証が可能

    Args:
        blocks: ソート対象の ParsedBlock リスト。
        image_width: 元画像の幅（px）。None の場合はクラスタリング内で推定。

    Returns:
        ソート済みの ParsedBlock リスト。
    """
    if not blocks:
        return []

    # 両方のソートを常に実行
    order_result = (
        _sort_by_reading_order(blocks)
        if _has_full_reading_order(blocks)
        else None
    )
    cluster_result = _sort_by_columns(blocks, image_width)

    if order_result is None:
        # reading_order が不完全 → クラスタリングを採用
        logger.debug(
            "sort_blocks: reading_order incomplete (%d/%d blocks have value). "
            "Falling back to column clustering.",
            sum(1 for b in blocks if b.reading_order is not None),
            len(blocks),
        )
        return cluster_result

    # 両結果が一致しているかをログで検証
    order_ids   = [id(b) for b in order_result]
    cluster_ids = [id(b) for b in cluster_result]
    if order_ids != cluster_ids:
        # 不一致箇所を見つけてデバッグログに記録
        diffs = [
            (i, o.tag, o.box, c.tag, c.box)
            for i, (o, c) in enumerate(zip(order_result, cluster_result))
            if id(o) != id(c)
        ]
        logger.debug(
            "sort_blocks: reading_order vs cluster mismatch at %d/%d positions. "
            "First diff → pos=%d order=(%s %s) cluster=(%s %s)",
            len(diffs), len(blocks),
            diffs[0][0], diffs[0][1], diffs[0][2], diffs[0][3], diffs[0][4],
        )
    else:
        logger.debug("sort_blocks: reading_order and cluster agree on all %d blocks.", len(blocks))

    # reading_order が完全な場合はそちらを採用
    return order_result


# ---------------------------------------------------------------------------
# データクラス
# ---------------------------------------------------------------------------

@dataclass
class ParsedLayout:
    """layout出力全体をタグごとに整理したデータクラス"""
    header_info: list[ParsedBlock] = field(default_factory=list)
    main_question: list[ParsedBlock] = field(default_factory=list)
    sub_question: list[ParsedBlock] = field(default_factory=list)
    qa_pair: list[ParsedBlock] = field(default_factory=list)
    question: list[ParsedBlock] = field(default_factory=list)
    solution: list[ParsedBlock] = field(default_factory=list)
    memo: list[ParsedBlock] = field(default_factory=list)
    scratchpad: list[ParsedBlock] = field(default_factory=list)
    visuals: list[ParsedBlock] = field(default_factory=list)
    self_correction: list[ParsedBlock] = field(default_factory=list)
    image_width: int | None = None  # 元画像の幅（クラスタリングのスケール基準）

    def main_blocks(self) -> list[ParsedBlock]:
        """採点・本文表示の対象ブロックを読み順で返す（メインレーン）。

        reading_order が全ブロックに揃っている場合は VLM の出力順を採用し、
        不完全な場合は xmin クラスタリングによる列検出順にフォールバックする。
        両方を常に計算してログで差分を記録する。

        memo・visuals は補足情報としてここから除外し、side_blocks() で扱う。
        採点ロジック（evaluate_solutions 等）の block_index は、この
        main_blocks() の配列インデックスを基準とする。
        """
        blocks = (
            self.header_info
            + self.main_question
            + self.sub_question
            + self.qa_pair
            + self.question
            + self.solution
            + self.scratchpad
            + self.self_correction
        )
        return sort_blocks(blocks, self.image_width)

    def side_blocks(self) -> list[ParsedBlock]:
        """補足表示用（メモ・図）ブロックを読み順で返す（サブレーン）。

        採点対象外。デジタルノート上ではメインレーンの横に
        対応するY座標の高さで表示することを想定。
        """
        blocks = self.memo + self.visuals
        return sort_blocks(blocks, self.image_width)

    def all_blocks(self) -> list[ParsedBlock]:
        """全タグのブロックをページ順（box上端のymin）で返す。

        注意: 採点ロジックでは使用しないこと。採点・メイン表示には
        main_blocks() を使う。このメソッドは後方互換・デバッグ用に残す。
        """
        all_b = (
            self.header_info
            + self.main_question
            + self.sub_question
            + self.qa_pair
            + self.question
            + self.solution
            + self.memo
            + self.scratchpad
            + self.visuals
            + self.self_correction
        )
        return sorted(all_b, key=lambda b: b.box[0] if b.box else 0)

    # 数式と判定するパターン
    _MATH_PATTERN = re.compile(
        r"^=|[∫∑∏√∞±×÷]|\\[a-zA-Z]+\{|f'\(|y'\s*=|[a-zA-Z]'\s*\(|"
        r"\^|_\{|\$|d[xy]/d[xy]|lim|sin|cos|tan|log|ln"
    )

    def _is_math(self, text: str) -> bool:
        """テキストが数式かどうかを判定する"""
        if re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', text):
            return False
        return bool(self._MATH_PATTERN.search(text))

    def _block_to_markdown_line(self, block: ParsedBlock) -> str | None:
        """1ブロックをMarkdown行に変換する（to_markdown内部用）"""
        if block.text.strip().lower() == "none":
            return None
        if block.tag == "header_info":
            return f"**{block.text}**"
        elif block.tag == "main_question":
            return f"## {block.text}"
        elif block.tag in ("sub_question", "question"):
            return f"### {block.text}"
        elif block.tag == "qa_pair":
            return f"### {block.text}"
        elif block.tag == "solution":
            if self._is_math(block.text):
                text = block.text.strip()
                if text.startswith("$") and text.endswith("$") and not text.startswith("$$"):
                    text = text[1:-1].strip()
                # 全体を $$ で囲むので、途中の「$」(「A+B = $\\begin{pmatrix}…$」の形)は外す
                text = re.sub(r"(?<!\\)\$", "", text).strip()
                return f"$$\n{text}\n$$"
            else:
                return block.text
        elif block.tag == "memo":
            return f"> 📝 {block.text}"
        elif block.tag == "scratchpad":
            return f"*（下書き）{block.text}*"
        elif block.tag == "visuals":
            return f"[図: {block.text}]"
        elif block.tag == "self_correction":
            return f"> ✏️ {block.text}"
        return None

    def to_markdown(self) -> str:
        """全タグの内容をMarkdown形式に変換する（ページ上の位置順を維持）。

        注意: フィードバック生成等の用途向け。表示用には
        main_blocks()/side_blocks() を使い分けること。
        """
        lines: list[str] = []
        for block in self.all_blocks():
            line = self._block_to_markdown_line(block)
            if line is not None:
                lines.append(line)
        return "\n\n".join(lines)

    def to_feedback_context(self) -> str:
        """LLMへのフィードバック生成用に全タグの内容をまとめたテキストを返す"""
        sections: list[str] = []
        if self.header_info:
            sections.append("[単元情報]\n" + "\n".join(b.text for b in self.header_info))
        if self.main_question:
            sections.append("[大問・前提条件]\n" + "\n".join(b.text for b in self.main_question))
        if self.sub_question:
            sections.append("[小問]\n" + "\n".join(b.text for b in self.sub_question))
        if self.qa_pair:
            sections.append("[穴埋め問題]\n" + "\n".join(b.text for b in self.qa_pair))
        if self.question:
            sections.append("[問題]\n" + "\n".join(b.text for b in self.question))
        if self.solution:
            sections.append("[解答・計算過程]\n" + "\n".join(b.text for b in self.solution))
        if self.memo:
            sections.append("[メモ・注意点]\n" + "\n".join(b.text for b in self.memo))
        if self.scratchpad:
            sections.append("[下書き]\n" + "\n".join(b.text for b in self.scratchpad))
        if self.visuals:
            sections.append("[図・グラフ]\n" + "\n".join(b.text for b in self.visuals))
        if self.self_correction:
            sections.append("[自己修正・添削]\n" + "\n".join(b.text for b in self.self_correction))
        return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# 座標変換
# ---------------------------------------------------------------------------

def _normalize_box(
    v1: int, v2: int, v3: int, v4: int,
    image_width: int | None,
    image_height: int | None,
) -> tuple[int, int, int, int]:
    """VLM出力の座標4値を (ymin, xmin, ymax, xmax) の実ピクセル座標に変換する。

    背景:
        プロンプトでは <box>(ymin,xmin,ymax,xmax)</box> の順・0-1000正規化での
        出力を指示しているが、実際のVLM出力は (xmin,ymin,xmax,ymax) の順で
        返ってくることが実データ検証で判明している（2026-06-11 調査）。
        そのため、受け取った4値は (xmin, ymin, xmax, ymax) として解釈し、
        画像サイズが分かる場合は 0-1000 正規化値を実ピクセルへ変換する。

    Args:
        v1, v2, v3, v4: VLM出力をそのまま読んだ4値（出力順）
        image_width, image_height: 元画像の実ピクセルサイズ。
            Noneの場合は正規化変換を行わず、値をそのまま実ピクセルとして扱う
            （画像サイズが取得できない呼び出し元との後方互換のため）。

    Returns:
        (ymin, xmin, ymax, xmax) の実ピクセル座標
    """
    # 実際の出力順は (xmin, ymin, xmax, ymax)
    xmin, ymin, xmax, ymax = v1, v2, v3, v4

    if image_width and image_height:
        xmin = round(xmin / 1000 * image_width)
        xmax = round(xmax / 1000 * image_width)
        ymin = round(ymin / 1000 * image_height)
        ymax = round(ymax / 1000 * image_height)

    return (ymin, xmin, ymax, xmax)


# ---------------------------------------------------------------------------
# パース処理
# ---------------------------------------------------------------------------

def parse_layout(
    raw: str,
    classified_blocks: list[dict] | None = None,
    image_width: int | None = None,
    image_height: int | None = None,
) -> ParsedLayout:
    """
    raw: VLMが返したlayout形式の生文字列
    classified_blocks: Ollamaが分類したブロックリスト（Noneの場合は旧形式として処理）
    image_width, image_height: 元画像の実ピクセルサイズ。
        指定すると、VLMが返す0-1000正規化座標を実ピクセルに変換する。
        Noneの場合は変換せず、値をそのまま実ピクセルとして扱う（後方互換）。
    Returns:
        ParsedLayout: タグごとに整理されたデータ
    """

    # 新形式：<ref>text</ref> <box>(...)</box> <order>N</order>
    # <order> タグは省略可能（後方互換のため）
    # </box> も省略可能（VLMが閉じタグを出力しないケースへの対応）
    new_pattern = re.compile(
        r'<ref>(.*?)</ref>\s*<box>\s*\(?\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)?\s*>?\s*(?:</box>)?'
        r'(?:\s*<order>\s*(\d+)\s*</order>)?',
        re.DOTALL,
    )

    # 旧形式：タグあり [tag] <ref>text</ref> <box>...</box>
    # </box> も省略可能（VLMが閉じタグを出力しないケースへの対応）
    old_pattern = re.compile(
        r'[\[<](\w+)[\]>][^<]*<ref>(.*?)</ref>\s*<box>\((\d+),(\d+),(\d+),(\d+)\)>?(?:</box>)?'
        r'(?:\s*<order>(\d+)</order>)?',
        re.DOTALL,
    )

    result = ParsedLayout(image_width=image_width)

    # classified_blocksがある場合は新形式として処理
    if classified_blocks is not None:
        raw_blocks = []
        for i, match in enumerate(new_pattern.finditer(raw)):
            text = match.group(1).strip()
            box = _normalize_box(
                int(match.group(2)),
                int(match.group(3)),
                int(match.group(4)),
                int(match.group(5)),
                image_width,
                image_height,
            )
            # <order> タグが存在すれば取得、なければ None
            reading_order = int(match.group(6)) if match.group(6) is not None else None
            raw_blocks.append({
                "index": i,
                "text": text,
                "box": box,
                "reading_order": reading_order,
            })

        # Ollamaの分類結果をindexで対応付け
        tag_map = {b["index"]: b.get("tag", "memo") for b in classified_blocks}

        for rb in raw_blocks:
            i = rb["index"]
            text = rb["text"]
            box = rb["box"]
            reading_order = rb["reading_order"]
            tag = tag_map.get(i, "memo")

            block = ParsedBlock(tag=tag, text=text, box=box, reading_order=reading_order)

            if tag == "header_info":
                result.header_info.append(block)
            elif tag == "main_question":
                result.main_question.append(block)
            elif tag == "sub_question":
                result.sub_question.append(block)
            elif tag == "qa_pair":
                result.qa_pair.append(block)
            elif tag == "question":
                if re.match(r'^Q\d+\s', text.strip()) and len(text.strip()) < 20:
                    block = ParsedBlock(tag="header_info", text=text, box=box, reading_order=reading_order)
                    result.header_info.append(block)
                else:
                    result.question.append(block)
            elif tag == "solution":
                result.solution.append(block)
            elif tag == "memo":
                result.memo.append(block)
            elif tag == "scratchpad":
                xmin = box[1]
                if xmin < 600:
                    result.scratchpad.append(block)
            elif tag == "visuals":
                result.visuals.append(block)
            elif tag == "self_correction":
                result.self_correction.append(block)

    else:
        # 旧形式（後方互換）
        for match in old_pattern.finditer(raw):
            tag = match.group(1).strip()
            text = match.group(2).strip()
            box = _normalize_box(
                int(match.group(3)),
                int(match.group(4)),
                int(match.group(5)),
                int(match.group(6)),
                image_width,
                image_height,
            )
            reading_order = int(match.group(7)) if match.group(7) is not None else None
            block = ParsedBlock(tag=tag, text=text, box=box, reading_order=reading_order)

            if tag == "header_info":
                result.header_info.append(block)
            elif tag == "main_question":
                result.main_question.append(block)
            elif tag == "sub_question":
                result.sub_question.append(block)
            elif tag == "qa_pair":
                result.qa_pair.append(block)
            elif tag == "question":
                if re.match(r'^Q\d+', text.strip()):
                    block = ParsedBlock(tag="header_info", text=text, box=box, reading_order=reading_order)
                    result.header_info.append(block)
                else:
                    result.question.append(block)
            elif tag == "solution":
                result.solution.append(block)
            elif tag == "memo":
                result.memo.append(block)
            elif tag == "scratchpad":
                xmin = box[1]
                if xmin < 600:
                    result.scratchpad.append(block)
            elif tag == "visuals":
                result.visuals.append(block)
            elif tag == "self_correction":
                result.self_correction.append(block)

    return result


# ---------------------------------------------------------------------------
# 動作確認用
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("=== テスト1: <order>タグあり（複数列）===")
    sample_with_order = """
<ref>Date: 2026.03.19</ref> <box>(87,80,363,113)</box> <order>0</order>
<ref>単元：微分法</ref> <box>(80,108,616,142)</box> <order>1</order>
<ref>問題 (1): $x^2 + 2x = 0$</ref> <box>(100,10,130,250)</box> <order>2</order>
<ref>$x(x+2)=0$</ref> <box>(140,10,170,250)</box> <order>3</order>
<ref>$x=0, -2$</ref> <box>(180,10,210,250)</box> <order>4</order>
<ref>問題 (2): $x^2 - 3x + 2 = 0$</ref> <box>(100,260,130,500)</box> <order>5</order>
<ref>$(x-1)(x-2)=0$</ref> <box>(140,260,170,500)</box> <order>6</order>
<ref>$x=1, 2$</ref> <box>(180,260,210,500)</box> <order>7</order>
"""
    classified = [
        {"index": 0, "tag": "header_info"},
        {"index": 1, "tag": "header_info"},
        {"index": 2, "tag": "question"},
        {"index": 3, "tag": "solution"},
        {"index": 4, "tag": "solution"},
        {"index": 5, "tag": "question"},
        {"index": 6, "tag": "solution"},
        {"index": 7, "tag": "solution"},
    ]
    parsed = parse_layout(sample_with_order, classified_blocks=classified, image_width=600, image_height=800)
    print("main_blocks（reading_order採用）:")
    for b in parsed.main_blocks():
        print(f"  order={b.reading_order}  [{b.tag}] {b.text[:40]}")

    print("\n=== テスト2: <order>タグなし（クラスタリングにフォールバック）===")
    # 1列ノート想定: VLM実際の出力順 (xmin,ymin,xmax,ymax), 0-1000正規化
    # xmin≈80, xmax≈900 で全ブロックがほぼ同幅 → 1列として検出される想定
    sample_no_order = """
<ref>Date: 2026.03.19</ref> <box>(80,80,900,113)</box>
<ref>単元：微分法(積、合成関数の微分)</ref> <box>(80,108,900,142)</box>
<ref>問題：$f(x) = (x^2+1)(2x-3)$ を微分せよ。</ref> <box>(80,177,900,211)</box>
<ref>$f'(x) = (x^2+1)'(2x-3) + (x^2+1)(2x-3)'$</ref> <box>(80,220,900,254)</box>
<ref>$= 6x^2 - 6x + 2$</ref> <box>(80,301,900,327)</box>
"""
    classified2 = [
        {"index": 0, "tag": "header_info"},
        {"index": 1, "tag": "header_info"},
        {"index": 2, "tag": "question"},
        {"index": 3, "tag": "solution"},
        {"index": 4, "tag": "solution"},
    ]
    parsed2 = parse_layout(sample_no_order, classified_blocks=classified2, image_width=3024, image_height=4032)
    print("main_blocks（クラスタリング採用）:")
    for b in parsed2.main_blocks():
        print(f"  order={b.reading_order}  ymin={b.box[0]}  [{b.tag}] {b.text[:40]}")

    print("\n=== テスト3: <order>重複（クラスタリングにフォールバック）===")
    # orderが重複 → クラスタリングにフォールバック
    # VLM実際の出力順 (xmin,ymin,xmax,ymax): 1列ノート、ymin順が正解
    sample_dup_order = """
<ref>問題 (1)</ref> <box>(80,100,500,130)</box> <order>0</order>
<ref>解答 (1)</ref> <box>(80,140,500,170)</box> <order>0</order>
<ref>問題 (2)</ref> <box>(80,200,500,230)</box> <order>1</order>
"""
    classified3 = [
        {"index": 0, "tag": "question"},
        {"index": 1, "tag": "solution"},
        {"index": 2, "tag": "question"},
    ]
    parsed3 = parse_layout(sample_dup_order, classified_blocks=classified3, image_width=600, image_height=400)
    print("main_blocks（order重複→クラスタリング採用）:")
    for b in parsed3.main_blocks():
        print(f"  order={b.reading_order}  ymin={b.box[0]}  [{b.tag}] {b.text[:40]}")