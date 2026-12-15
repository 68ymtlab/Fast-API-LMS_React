"""参考図（data/auxfigs/html）の数値の自動検査の土台。図を実際のブラウザで開いて動かし、画面の値と描いた線を読んで、
テスト側で独立に計算した値と比べる（図の JavaScript の計算は信用しない）。

実行（tutor/ で）：
    uv run -q --python 3.12 --with playwright --with sympy python tests_auxfigs/run.py            # 全部の図
    uv run -q --python 3.12 --with playwright --with sympy python tests_auxfigs/run.py S26-1      # 図を選ぶ
    uv run -q --python 3.12 --with playwright --with sympy python tests_auxfigs/run.py --mutate   # わざと壊した図で、テストが落ちることも確かめる
ふつうのテスト（tests/）とは別のフォルダ：ブラウザ（Playwright）が要るので、既定の discover には入れない。

テストの書き方（test_S26_1.py が見本）：
- FID と、必要なら MUTATIONS（[(説明, 図の HTML の中の文字列, 置き換え後)]）を置く。MUTATIONS は「図をこう壊したら、このテストは落ちる」の一覧。
- 期待する値は、教科書の例の数（テストに直接書く）から Python で計算する。図のコードの定数や式を写さない。
- 表示は小数に丸めてあるので、丸めの幅を見込んだ許容誤差で比べる。
"""
from __future__ import annotations

import atexit
import os
import re
import unittest
from pathlib import Path

HTML_DIR = Path(os.environ.get("AUXFIG_HTML_DIR") or (Path(__file__).resolve().parents[1] / "data" / "auxfigs" / "html"))
VIEWPORT = {"width": 380, "height": 760}  # 画面の iframe と同じ大きさ

_pw = None
_browser = None


def browser():
    global _pw, _browser
    if _browser is None:
        from playwright.sync_api import sync_playwright
        _pw = sync_playwright().start()
        _browser = _pw.chromium.launch()
        atexit.register(_close)
    return _browser


def _close():
    global _pw, _browser
    try:
        if _browser:
            _browser.close()
        if _pw:
            _pw.stop()
    finally:
        _pw = _browser = None


_NUM = re.compile(r"[-−–]?\s*(?:\d+(?:\.\d+)?|\.\d+)")


def num(s: str) -> float:
    """画面の数（全角のマイナス・空白入り）を float に。"""
    m = _NUM.search(s)
    if not m:
        raise ValueError(f"数が読めない: {s!r}")
    return float(re.sub(r"\s+", "", m.group(0)).replace("−", "-").replace("–", "-"))


def nums(s: str) -> list[float]:
    """文字列の中の数を順に（添字・べきの数字も拾うので、読む範囲を絞ってから使う）。"""
    return [float(re.sub(r"\s+", "", m).replace("−", "-").replace("–", "-")) for m in _NUM.findall(s)]


def norm(s: str) -> str:
    """比べやすい形に：空白をつめ、全角のマイナスを半角に。"""
    return re.sub(r"\s+", " ", (s or "").replace(" ", " ").replace("−", "-").replace("–", "-")).strip()


class FigureCase(unittest.TestCase):
    """1 枚の図のテスト。FID を置く。各テストは開き直した図（最初の状態）から始まる。"""

    FID = ""
    SETTLE_MS = 120  # 操作のあと、描き直しを待つ時間

    def setUp(self):
        path = HTML_DIR / f"{self.FID}.html"
        self.assertTrue(path.is_file(), f"図が無い: {path}")
        self.page = browser().new_page(viewport=VIEWPORT, device_scale_factor=1)
        self.js_errors: list[str] = []
        self.page.on("pageerror", lambda e: self.js_errors.append(str(e)[:200]))
        self.page.goto(path.as_uri())
        self.page.wait_for_timeout(300)

    def tearDown(self):
        errs = list(self.js_errors)
        self.page.close()
        self.assertEqual(errs, [], "図の JavaScript がエラーを出した")

    # ---- 読む ----
    def text(self, selector: str) -> str:
        return norm(self.page.locator(selector).first.inner_text())

    def body_text(self) -> str:
        return norm(self.page.locator("body").inner_text())

    def svg_text(self, selector: str = "svg") -> list[str]:
        """SVG の中の文字（1 つの text 要素ごと）。"""
        return [norm(t) for t in self.page.locator(f"{selector} text").all_text_contents()]

    def attrs(self, selector: str, names: list[str]) -> list[dict]:
        """要素ごとの属性（数に読めるものは float）。線・円・点の座標を読むのに使う（SVG の viewBox の単位）。"""
        js = """(els, names) => els.map(e => Object.fromEntries(names.map(n => [n, e.getAttribute(n)])))"""
        out = self.page.locator(selector).evaluate_all(js, names)
        for d in out:
            for k, v in list(d.items()):
                try:
                    d[k] = float(v)
                except (TypeError, ValueError):
                    pass
        return out

    def lines(self, selector: str) -> list[dict]:
        """line 要素を、始点から終点への向き（数学の向き：上が正）つきで。dx, dy は viewBox の単位。"""
        out = self.attrs(selector, ["x1", "y1", "x2", "y2", "stroke", "stroke-dasharray", "opacity"])
        for d in out:
            d["dx"], d["dy"] = d["x2"] - d["x1"], -(d["y2"] - d["y1"])
        return out

    # ---- 動かす ----
    def set_range(self, selector: str, value) -> None:
        """スライダーを値にする（人が動かしたときと同じ input・change を出す）。"""
        self.page.locator(selector).first.evaluate(
            """(el, v) => { el.value = String(v); el.dispatchEvent(new Event('input', {bubbles: true}));
                            el.dispatchEvent(new Event('change', {bubbles: true})); }""", value)
        self.page.wait_for_timeout(self.SETTLE_MS)

    def click(self, selector: str, wait_ms: int | None = None) -> None:
        """本物のマウスで押す（pointer のイベントで動く図もあるので、JS の click() は使わない）。"""
        loc = self.page.locator(selector).first
        loc.scroll_into_view_if_needed()
        b = loc.bounding_box()
        self.page.mouse.click(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        self.page.wait_for_timeout(self.SETTLE_MS if wait_ms is None else wait_ms)

    def drag(self, start: tuple[float, float], end: tuple[float, float], steps: int = 8) -> None:
        """ページの座標で、押して動かして離す。"""
        self.page.mouse.move(*start)
        self.page.mouse.down()
        self.page.mouse.move(*end, steps=steps)
        self.page.mouse.up()
        self.page.wait_for_timeout(self.SETTLE_MS)

    def svg_to_page(self, selector: str, x: float, y: float) -> tuple[float, float]:
        """SVG の viewBox の座標 → ページの座標（ドラッグの位置を決めるのに使う）。"""
        return tuple(self.page.locator(selector).first.evaluate(
            """(svg, p) => { const m = svg.getScreenCTM(); const q = new DOMPoint(p[0], p[1]).matrixTransform(m); return [q.x, q.y]; }""",
            [x, y]))

    # ---- 比べる ----
    def assertClose(self, got, want, tol: float, msg: str = "") -> None:
        got, want = list(got) if hasattr(got, "__iter__") else [got], list(want) if hasattr(want, "__iter__") else [want]
        self.assertEqual(len(got), len(want), f"{msg}: 個数が違う {got} / {want}")
        for g, w in zip(got, want):
            self.assertLessEqual(abs(float(g) - float(w)), tol, f"{msg}: 画面 {got} / 計算 {want}（許容 {tol}）")
