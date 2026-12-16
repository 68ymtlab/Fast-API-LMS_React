"""採点の計算で note を止められないことの回帰テスト(レビューで再現された入力)。

使い方(note のコンテナの中で動かす。イメージに tests/ は入っていないので、標準入力で渡す):
    docker compose exec -T note python - < note/tests/test_grading_limits.py
pytest があれば、note/ で `python -m pytest tests/test_grading_limits.py` でも動く。
"""
from __future__ import annotations

import os
import sys
import threading
import time

# note/ をパスに入れる(標準入力で渡したときは、コンテナの /app)
for _p in (os.path.join(os.path.dirname(os.path.abspath(__file__)), "..") if "__file__" in globals() else "", "/app"):
    if _p and os.path.isdir(os.path.join(_p, "app")) and _p not in sys.path:
        sys.path.insert(0, _p)


def _quick(fn, limit: float):
    t = time.monotonic()
    try:
        r = fn()
    except Exception as exc:          # 断られるのも可(すぐに終わればよい)
        r = exc
    took = time.monotonic() - t
    assert took < limit, f"{took:.1f} 秒かかった(上限 {limit} 秒)"
    return r


# ---- 1. _mag が割り算の分母を無視していた(小さな数で割ると巨大になる) ----
def test_division_by_small_number_is_rejected():
    from app.services.safe_expr import UnsafeExpression, parse_safe
    for text in ["x**(1/10**-200)", "(1/(1/10)**200)**(1/(1/10)**200)", "2**(1/0.0001)"]:
        r = _quick(lambda t=text: parse_safe(t), 2.0)
        assert isinstance(r, UnsafeExpression), f"{text} が断られなかった: {r!r}"


# ---- 2. 小文字の e(LaTeX の e は sp.E になるが、式の中の名前は e のまま)を、大きさ 1 とみなしていた ----
def test_lowercase_e_tower_is_rejected():
    from app.services.math_check import latex_to_expr
    for text in ["e^{e^{e^{e^{e}}}}", "e^{e^{e^{e}}}"]:
        r = _quick(lambda t=text: latex_to_expr(t), 2.0)
        assert r is None or isinstance(r, Exception), f"{text} が読めてしまった: {r!r}"


def test_normal_expressions_still_parse():
    from app.services.math_check import latex_to_expr
    for text in ["x/(x+1)", "e^{-x}", "\\frac{1}{2}x^2", "2^{10}", "\\frac{1}{(x+1)^{2}}", "10^{-5}", "e^{2x}\\sin x"]:
        assert latex_to_expr(text) is not None, f"普通の式 {text} が読めなくなった"


# ---- 3. 見積もりをすり抜けても、採点は別プロセスで上限つき。note(親)は止まらない ----
def test_runaway_evaluation_does_not_stop_note():
    from fastapi import HTTPException

    import app.services.documents as docs

    saved = (docs._evaluate_blocks, docs.EVAL_CPU_SECONDS, docs.EVAL_MEMORY_MB)
    try:
        docs.EVAL_CPU_SECONDS = 3
        docs.EVAL_MEMORY_MB = 256

        def cpu_hog(*_a, **_k):           # 見積もりをすり抜けた重い計算のかわり
            while True:
                pass

        def memory_hog(*_a, **_k):
            chunks = []
            while True:
                chunks.append(bytearray(50 * 1024 * 1024))

        blocks = [{"tag": "question", "text": "x を求めよ"}, {"tag": "solution", "text": "$x$"}]
        for hog in (cpu_hog, memory_hog):
            docs._evaluate_blocks = hog
            alive = []
            ticker = threading.Thread(target=lambda: [alive.append(1) or time.sleep(0.2) for _ in range(20)])
            ticker.start()
            t = time.monotonic()
            try:
                docs.evaluate_blocks(blocks, ollama=None)
                raise AssertionError("再評価が上限で止まらなかった")
            except HTTPException as exc:
                assert exc.status_code == 422, exc.status_code
            assert time.monotonic() - t < 30, "上限で止まるまでに時間がかかりすぎ"
            # ノートの変換(reserved)のときは、採点だけ諦めて続ける
            r = docs.evaluate_blocks(blocks, ollama=None, reserved=True)
            assert r == {"solution_evaluations": [], "problem_evaluations": [], "unit_assignments": {}}
            ticker.join()
            assert len(alive) == 20, "採点の間、ほかの処理(親のスレッド)が止まっていた"
    finally:
        docs._evaluate_blocks, docs.EVAL_CPU_SECONDS, docs.EVAL_MEMORY_MB = saved


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   - {name}")
            except Exception as exc:
                failed += 1
                print(f"FAIL - {name}: {exc}")
    print(f"結果: {'失敗あり' if failed else 'すべて成功'}")
    sys.exit(1 if failed else 0)