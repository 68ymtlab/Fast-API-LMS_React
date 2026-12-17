"""時間切れ・429（混雑）と、接続できない（故障）の区別が、v2 の受け口を通っても残る。

落とすと、1 人の質問が時間切れになっただけで全員に「メンテナンス中」と出る（scripts/tests/test_tutor_overload.sh が落ちた）。
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "core"), str(ROOT / "app")]

import v2_adapter as V2A  # noqa: E402
from llm_errors import LLMDownAbort, is_overload_signal  # noqa: E402
from v2 import turn as T  # noqa: E402


def _aborted(cause):
    try:
        raise LLMDownAbort("x") from cause
    except LLMDownAbort as exc:
        return exc


class OverloadTests(unittest.TestCase):
    def raised(self, exc):
        s = V2A.V2Session()
        with mock.patch.object(T, "_dispatch", side_effect=exc), mock.patch.object(V2A, "_v2", return_value=T):
            with self.assertRaises(LLMDownAbort) as cm:
                s.handle_turn("固有値とは何ですか")
        return cm.exception

    def test_slow_or_429_stays_an_overload(self):
        for exc in (TimeoutError("read timed out"), _aborted(TimeoutError("t")), RuntimeError("http://x -> 429: busy")):
            with self.subTest(repr(exc)):
                self.assertTrue(is_overload_signal(self.raised(exc)))

    def test_unreachable_stays_down(self):
        for exc in (ConnectionRefusedError("refused"), _aborted(ConnectionRefusedError("r")), RuntimeError("http://x -> 502: bad")):
            with self.subTest(repr(exc)):
                self.assertFalse(is_overload_signal(self.raised(exc)))


if __name__ == "__main__":
    unittest.main()
