from __future__ import annotations

import io
import logging
import re
import threading
import time
from dataclasses import dataclass
from html import unescape
from pathlib import Path
from typing import List

import html2text
from PIL import Image, ImageOps

from .config import settings
from .local_qwen import GenerationResult, LocalQwenUnavailable, get_local_qwen_client


# ---- 処理時間の計測ログ(時間の最適化のために埋め込み。grep TIMING で拾える) ----
_timing_logger = logging.getLogger("notevlm.timing")
if not _timing_logger.handlers:  # アプリ側のログ設定に関係なく、INFO を標準エラーに出す
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _timing_logger.addHandler(_h)
    _timing_logger.setLevel(logging.INFO)
    _timing_logger.propagate = False


def _log_timing(stage: str, **fields) -> None:
    """[TIMING] stage=... key=value ... の1行を出す(秒は小数2桁)。thread は同時実行の見分け用。"""
    parts = [f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in fields.items()]
    _timing_logger.info("[TIMING] stage=%s thread=%s %s", stage, threading.current_thread().name, " ".join(parts))


class QwenClientError(RuntimeError):
    """QwenClientに関連する例外クラス"""
    pass


@dataclass
class PreparedImage:
    data: bytes
    width: int
    height: int


@dataclass
class PageConversion:
    content: str
    model_prepare_seconds: float
    inference_seconds: float
    image: PreparedImage | None = None


@dataclass
class DigitalizationResult:
    pages: List[PageConversion]
    total_seconds: float


# ---------- 受け付ける画像(小さなファイルで、巨大な画像を展開させられないように) ----------
# 受け付ける形式。中身(Pillow が判定した形式)で確かめる。ファイル名の拡張子は信じない
ALLOWED_IMAGE_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
# 画素数の上限。スマホのカメラ(最大 4800 万画素ほど)は通し、それより大きいものは断る。
# 12000×12000(1億4400万画素)のような画像は、展開すると数 GB のメモリを使うため
MAX_IMAGE_PIXELS = 50_000_000
# Pillow 自身の上限もそろえる(画像を開くどの経路でも、上限の2倍を超えると例外になる)
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
# 前処理(影除去など)の前に、長い辺をこの大きさまで縮める。前処理は画像の何倍ものメモリを使うため。
# VLM に渡すときは、さらに小さくする(local_qwen の _max_side)ので、読み取りの精度には影響しない
PREPARE_MAX_SIDE = 4096


class ImageRejected(ValueError):
    """受け付けない画像(形式が違う・大きすぎる・壊れている)。メッセージは学生に見せてよい文"""


def check_image(file_path: Path) -> str:
    """画像の中身を確かめて、拡張子(png / jpg / webp)を返す。受け付けないときは ImageRejected。
    画素はまだ展開しない(ヘッダーだけ読む)ので、大きな画像でもメモリは使わない"""
    try:
        with Image.open(file_path) as img:
            fmt = img.format
            w, h = img.size
    except Image.DecompressionBombError:
        raise ImageRejected("画像が大きすぎます。小さくしてからアップロードしてください。")
    except Exception:
        raise ImageRejected("画像を読み込めませんでした。JPEG・PNG・WebP の画像をアップロードしてください。")
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ImageRejected("対応していない画像の形式です。JPEG・PNG・WebP の画像をアップロードしてください。")
    if w <= 0 or h <= 0 or w * h > MAX_IMAGE_PIXELS:
        raise ImageRejected("画像が大きすぎます。小さくしてからアップロードしてください。")
    return ALLOWED_IMAGE_FORMATS[fmt]


class QwenClient:

    def __init__(self) -> None:
        self._markdown_converter = html2text.HTML2Text()
        self._markdown_converter.body_width = 0
        self._markdown_converter.ignore_images = True
        self._markdown_converter.ignore_links = False
        self._markdown_converter.single_line_break = True

    def digitalize(self, file_path: Path, target_format: str, model_id: str | None = None) -> DigitalizationResult:
        selected_model = model_id or settings.qwen_local_model
        t_prep = time.monotonic()
        images = self._prepare_images(file_path)
        prepare_seconds = time.monotonic() - t_prep
        _log_timing(
            "qwen_prepare",
            seconds=prepare_seconds,
            pages=len(images),
            sizes=",".join(f"{im.width}x{im.height}" for im in images),
        )
        started_at = time.monotonic()
        pages: List[PageConversion] = []

        total_pages = len(images)
        for index, image in enumerate(images, start=1):
            prompt = self._build_prompt(
                target_format,
                page_number=index if total_pages > 1 else None,
                total_pages=total_pages if total_pages > 1 else None,
                model_id=selected_model,
            )
            
            t_call = time.monotonic()
            try:
                generation = self._call_local([image.data], prompt, selected_model)
            except Exception as e:
                _log_timing("qwen_page", page=f"{index}/{total_pages}", status="error",
                            call_total=time.monotonic() - t_call)
                raise QwenClientError(f"Inference failed: {str(e)}")
            call_seconds = time.monotonic() - t_call

            t_post = time.monotonic()
            content = self._postprocess_output(generation.content, target_format, selected_model)
            # call_total - model_prepare - inference が大きければ、画像変換や
            # local_qwen 内のロック待ち(他の要求を待っている時間)の疑いがある
            _log_timing(
                "qwen_page",
                page=f"{index}/{total_pages}",
                image=f"{image.width}x{image.height}",
                model_prepare=generation.model_prepare_seconds,
                inference=generation.inference_seconds,
                call_total=call_seconds,
                other=max(0.0, call_seconds - generation.model_prepare_seconds - generation.inference_seconds),
                postprocess=time.monotonic() - t_post,
                out_chars=len(generation.content or ""),
            )

            pages.append(PageConversion(
                content=content,
                model_prepare_seconds=generation.model_prepare_seconds,
                inference_seconds=generation.inference_seconds,
                image=image,
            ))

        total_seconds = time.monotonic() - started_at
        _log_timing("qwen_total", prepare=prepare_seconds, vlm=total_seconds,
                    all=prepare_seconds + total_seconds, pages=total_pages)
        return DigitalizationResult(pages=pages, total_seconds=total_seconds)

    def _build_prompt(self, target_format: str, *, page_number: int | None = None, total_pages: int | None = None, model_id: str | None = None) -> str:
        page_context = f" Focus on page {page_number}/{total_pages}." if page_number else ""
        if target_format == "layout":
            return (
                "Transcribe this math notebook image accurately.\n"
                "For each distinct block found in the image — including text, mathematical "
                "expressions, AND hand-drawn graphs/diagrams/figures — output its content, "
                "its bounding box location, and its reading order index.\n\n"
                "RULES:\n"
                "- Transcribe EXACTLY what the student wrote, INCLUDING any mathematical "
                "errors, missing terms, incomplete expressions, or incorrect notation. "
                "Do NOT auto-correct to the textbook-correct formula. Your job is OCR, "
                "not error correction. If a character is ambiguous or partially illegible "
                "due to messy handwriting, transcribe your best guess of what is ACTUALLY "
                "WRITTEN on the page, not what SHOULD be written mathematically.\n"
                "- CRITICAL EXAMPLE: If the student wrote something that looks like "
                "'(x^a)\\' = ax' but is missing the correct exponent term "
                "(e.g. the mathematically complete answer would be 'a x^{a-1}'), "
                "you MUST transcribe EXACTLY what appears in the image, even though "
                "it is mathematically incomplete or wrong. NEVER silently complete or "
                "fix a partial/incorrect answer.\n"
                "- Use LaTeX for ALL mathematical expressions.\n"
                "- Use \\begin{pmatrix}...\\end{pmatrix} for matrices.\n"
                "- Use $...$ for inline math and $$...$$ for display math.\n"
                "- Read blocks in natural reading order (top to bottom, left to right).\n"
                "- Each distinct text region is a separate block.\n"
                "- GRAPHS, DIAGRAMS, COORDINATE PLANES, and any hand-drawn figures are ALSO "
                "separate blocks. Detect the full bounding region of the figure (including its "
                "axes, curves, and labels) as ONE block. For its content, describe what the "
                "figure shows (e.g., type of graph, equation it represents, key labeled points "
                "or values) rather than transcribing it literally.\n"
                "- Do NOT repeat the same text multiple times.\n"
                "- Do NOT add any explanation or preamble.\n"
                "- reading_order: Assign a unique integer to each block representing the order "
                "a human reader would naturally read it. Start from 0. "
                "For multi-column layouts, number all blocks in column 1 first (top to bottom), "
                "then column 2, and so on from left to right.\n\n"
                "CRITICAL - OUTPUT FORMAT:\n"
                "You MUST output ONLY lines in this exact format:\n"
                "<ref>Transcribed LaTeX, text, or figure description</ref> <box>(ymin,xmin,ymax,xmax)</box> <order>N</order>\n\n"
                "EXAMPLE OUTPUT (single column):\n"
                "<ref>Date: 2026.03.19</ref> <box>(10,80,40,400)</box> <order>0</order>\n"
                "<ref>問題：$f(x) = x^2$ を微分せよ。</ref> <box>(50,80,80,600)</box> <order>1</order>\n"
                "<ref>$f'(x) = 2x$</ref> <box>(90,150,120,400)</box> <order>2</order>\n"
                "<ref>Graph: sine curve y=sin(x), 0≤x≤2π, with horizontal lines at y=1/2 and y=-1</ref> <box>(400,100,650,900)</box> <order>3</order>\n\n"
                "EXAMPLE OUTPUT (multi-column: column 1 first, then column 2):\n"
                "<ref>問題 (1): $x^2 + 2x = 0$ を解け。</ref> <box>(100,10,130,250)</box> <order>0</order>\n"
                "<ref>$x(x+2)=0$</ref> <box>(140,10,170,250)</box> <order>1</order>\n"
                "<ref>$x=0, -2$</ref> <box>(180,10,210,250)</box> <order>2</order>\n"
                "<ref>問題 (2): $x^2 - 3x + 2 = 0$ を解け。</ref> <box>(100,260,130,500)</box> <order>3</order>\n"
                "<ref>$(x-1)(x-2)=0$</ref> <box>(140,260,170,500)</box> <order>4</order>\n"
                "<ref>$x=1, 2$</ref> <box>(180,260,210,500)</box> <order>5</order>\n\n"
                "DO NOT output plain text without the <ref>, <box>, and <order> tags.\n"
                "DO NOT output any explanation, introduction, or summary.\n"
                "EVERY line MUST start with <ref> and end with </order>.\n"
                "Provide normalized coordinates (0-1000)."
                + page_context
            )

        if target_format == "markdown":
            return "Transcribe the document into clean GitHub-flavored Markdown. Use LaTeX for math." + page_context
        
        return "Convert the document into LaTeX body content." + page_context

    def _postprocess_output(self, content: str, target_format: str, model_id: str) -> str:
        content = content.strip()
        if target_format == "layout":
            content = self._normalize_latex(content)
        return content

    def _normalize_latex(self, content: str) -> str:
        """VLM出力のLaTeX表記を正規化する"""

        # \left( \begin{array}{...} ... \end{array} \right) の処理:
        # \hline を含む場合は増減表・符号表とみなしてそのまま保持する。
        # \hline を含まない場合は行列とみなして \begin{pmatrix}...\end{pmatrix} に変換する。
        content = re.sub(
            r'\\left\(\s*\\begin\{array\}\{[^}]*\}([\s\S]*?)\\end\{array\}\s*\\right\)',
            lambda m: m.group(0) if r'\hline' in m.group(1)
                      else r'\begin{pmatrix}' + m.group(1) + r'\end{pmatrix}',
            content
        )

        # \begin{array}{...} ... \end{array} の処理:
        # \hline を含む場合は増減表・符号表とみなしてそのまま保持する。
        # \hline を含まない場合は行列とみなして \begin{pmatrix}...\end{pmatrix} に変換する。
        content = re.sub(
            r'\\begin\{array\}\{[^}]*\}([\s\S]*?)\\end\{array\}',
            lambda m: m.group(0) if r'\hline' in m.group(1)
                      else r'\begin{pmatrix}' + m.group(1) + r'\end{pmatrix}',
            content
        )

        # \begin{align*} or \begin{align} → \begin{aligned}
        content = re.sub(
            r'\\begin\{align\*?\}([\s\S]*?)\\end\{align\*?\}',
            lambda m: f'\\begin{{aligned}}\n{m.group(1).strip()}\n\\end{{aligned}}',
            content
        )

        # \left[ \begin{matrix} ... \end{matrix} \right] → \begin{bmatrix}...\end{bmatrix}
        content = re.sub(
            r'\\left\[\s*\\begin\{matrix\}([\s\S]*?)\\end\{matrix\}\s*\\right\]',
            r'\\begin{bmatrix}\1\\end{bmatrix}',
            content
        )

        # \begin{matrix} → \begin{pmatrix}（括弧なしのmatrixはpmatrixに）
        content = re.sub(
            r'\\begin\{matrix\}([\s\S]*?)\\end\{matrix\}',
            r'\\begin{pmatrix}\1\\end{pmatrix}',
            content
        )

        # 不要なLaTeX命令を削除
        content = re.sub(r'\\label\{[^}]*\}', '', content)
        content = re.sub(r'\\tag\{[^}]*\}', '', content)

        return content

    @staticmethod
    def _enhance_image(img: Image.Image) -> Image.Image:
        """手書きノート向けの前処理（影除去＋CLAHE）"""
        import cv2
        import numpy as np

        img = img.convert("RGB")
        bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

        # 影除去：medianBlurで背景を推定して除算で照明ムラを除去
        bg = cv2.medianBlur(gray, 21)
        removed = cv2.divide(gray, bg, scale=255)

        # CLAHE：局所的にコントラストを適応強調
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(removed)

        # グレースケール→RGBに戻す
        result_rgb = cv2.cvtColor(enhanced, cv2.COLOR_GRAY2RGB)
        return Image.fromarray(result_rgb)

    def _prepare_images(self, file_path: Path) -> List[PreparedImage]:
        # 画像だけを扱う(PDF の処理は削除した)。形式と大きさは、ファイル名ではなく中身で確かめる
        check_image(file_path)
        with Image.open(file_path) as img:
            if img.format == "JPEG":
                img.draft("RGB", (PREPARE_MAX_SIDE, PREPARE_MAX_SIDE))   # JPEG は、縮めながら読み込む
            # スマホの写真は、向きを EXIF で持っている(画素は横倒しのまま)。向きを直してから使う
            # (直さないと、縦向きの写真が横倒しのまま VLM と画面に渡る)
            rgb = ImageOps.exif_transpose(img).convert("RGB")
        if max(rgb.size) > PREPARE_MAX_SIDE:
            rgb.thumbnail((PREPARE_MAX_SIDE, PREPARE_MAX_SIDE), Image.LANCZOS)
        enhanced = self._enhance_image(rgb)
        buf = io.BytesIO()
        enhanced.save(buf, format="PNG")
        return [PreparedImage(data=buf.getvalue(), width=enhanced.size[0], height=enhanced.size[1])]

    def _call_local(self, images: List[bytes], prompt: str, model_id: str) -> GenerationResult:
        try:
            client = get_local_qwen_client(model_id)
            pil_images = [Image.open(io.BytesIO(d)).convert("RGB") for d in images]
            return client.generate_with_metrics(pil_images, prompt)
        except Exception as exc:
            raise QwenClientError(f"Local inference failed: {exc}")


def get_qwen_client() -> QwenClient:
    return QwenClient()