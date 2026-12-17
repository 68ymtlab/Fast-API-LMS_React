"""tutor/playground/server.py のテスト（handle_turn は偽物に差し替える。ネットワーク・LLM 不要）。"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path

PLAYGROUND_DIR = Path(__file__).resolve().parents[1] / "playground"

try:
    from fastapi.testclient import TestClient  # httpx が要る
except Exception as e:  # noqa: BLE001
    TestClient = None
    _SKIP_REASON = f"fastapi.testclient を使えない: {e}"
else:
    _SKIP_REASON = ""


def load_server():
    """毎回新しいモジュールとして読み込む（セッションの状態をテストごとに分ける）。"""
    # 読み込み時に tutor/.env を環境変数へ入れるので、他のテストに漏れないよう元に戻す
    saved_env = dict(os.environ)
    try:
        spec = importlib.util.spec_from_file_location("playground_server_under_test", PLAYGROUND_DIR / "server.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
    return mod


def stub_response(text: str, n: int) -> dict:
    return {
        "kind": "answer", "text_md": f"echo: {text} (#{n})", "echo": None, "steps": [], "options": [],
        "allow_free_text": True, "check_question": None, "chips": [], "citations": [], "notice": None,
        "debug": {"route": "other", "char_count": len(text), "timings_ms": {"total": 1}},
    }


@unittest.skipIf(TestClient is None, _SKIP_REASON)
class PlaygroundServerTest(unittest.TestCase):
    def setUp(self):
        # /api/source は呼ばれるたびに tutor/.env を環境変数へ入れる（setup_env）。テストのあとで元に戻さないと、
        # 手元の .env の設定（TUTOR_FLOW=qa など）がほかのテストに漏れ、既定の流れを確かめるテストが落ちる
        saved_env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved_env)))
        self.server = load_server()
        self.calls: list[tuple[dict, dict]] = []

        def fake_handle_turn(state, request):
            self.calls.append((dict(state), dict(request)))
            n = state.get("n", 0) + 1
            return stub_response(request.get("text", ""), n), {**state, "n": n, "last": request.get("text")}

        self.server._handle_turn_override = fake_handle_turn
        self.client = TestClient(self.server.app)

    def post_turn(self, session_id, **body):
        r = self.client.post("/api/turn", json={"session_id": session_id, **body})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_turn_stream_sends_stages_then_done(self):
        import json as _json

        def progressing(state, request, on_progress=None):
            on_progress({"type": "stage", "key": "retrieval", "label": "教科書を探しています", "done_label": "教科書を探した", "elapsed_ms": 1})
            on_progress({"type": "stage", "key": "generate", "label": "回答を書いています", "done_label": "回答を書いた", "elapsed_ms": 2})
            return stub_response(request.get("text", ""), 1), {**state, "n": 1}

        self.server._handle_turn_override = progressing
        r = self.client.post("/api/turn_stream", json={"session_id": "st1", "text": "固有値って何"})
        self.assertEqual(r.status_code, 200)
        events = [_json.loads(x) for x in r.text.splitlines() if x.strip()]
        self.assertEqual([e["type"] for e in events], ["stage", "stage", "done"])
        self.assertEqual(events[0]["label"], "教科書を探しています")
        self.assertEqual(events[-1]["response"]["text_md"], "echo: 固有値って何 (#1)")
        self.assertEqual(events[-1]["response"]["_meta"]["turn"], 1)

    def test_turn_stream_without_progress_support(self):
        # on_progress を受け取らない handle_turn でも、最後の応答だけは返る
        import json as _json
        r = self.client.post("/api/turn_stream", json={"session_id": "st2", "text": "こんにちは"})
        events = [_json.loads(x) for x in r.text.splitlines() if x.strip()]
        self.assertEqual([e["type"] for e in events], ["done"])
        self.assertEqual(events[0]["response"]["kind"], "answer")

    def test_index_served(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("tutor_v2", r.text)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_turn_returns_stub_response(self):
        data = self.post_turn("s1", text="固有値って何ですか")
        self.assertEqual(data["kind"], "answer")
        self.assertEqual(data["text_md"], "echo: 固有値って何ですか (#1)")
        self.assertEqual(data["debug"]["route"], "other")
        self.assertEqual(data["_meta"]["session_id"], "s1")
        self.assertEqual(data["_meta"]["turn"], 1)
        # 要求は契約の 4 項目で渡り、session_id は渡らない
        _, req = self.calls[0]
        self.assertEqual(req, {"text": "固有値って何ですか", "choice_id": None, "matrix": None, "answer": None})

    def test_state_kept_per_session(self):
        self.post_turn("a", text="1")
        self.post_turn("a", text="2")
        self.post_turn("b", text="x")
        data = self.post_turn("a", text="3")
        self.assertEqual(data["text_md"], "echo: 3 (#3)")
        self.assertEqual(self.calls[1][0], {"n": 1, "last": "1"})
        self.assertEqual(self.calls[2][0], {})  # b は空の状態から
        self.assertEqual(self.calls[3][0], {"n": 2, "last": "2"})
        st = self.client.get("/api/state", params={"session_id": "b"}).json()
        self.assertEqual(st["state"], {"n": 1, "last": "x"})

    def test_matrix_request_passed_through(self):
        m = {"name": "A", "rows": [["1", "2"], ["3", "4"]], "operation": "det"}
        self.post_turn("m", text="", matrix=m)
        self.assertEqual(self.calls[0][1]["matrix"], m)

    def test_reset_clears_session(self):
        self.post_turn("r", text="1")
        self.post_turn("r", text="2")
        self.post_turn("other", text="z")
        r = self.client.post("/api/reset", json={"session_id": "r"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["cleared"])
        data = self.post_turn("r", text="again")
        self.assertEqual(data["text_md"], "echo: again (#1)")
        self.assertEqual(self.calls[-1][0], {})
        # 他のセッションは残る
        self.assertEqual(self.client.get("/api/state", params={"session_id": "other"}).json()["state"]["n"], 1)

    def test_import_failure_returns_error_kind(self):
        self.server._handle_turn_override = None

        def broken_import():
            raise ModuleNotFoundError("No module named 'v2'")

        self.server.import_handle_turn = broken_import
        data = self.post_turn("e", text="hi")
        self.assertEqual(data["kind"], "error")
        self.assertIn("No module named 'v2'", data["text_md"])
        self.assertEqual(data["options"], [])
        self.assertIn("traceback", data["debug"])
        health = self.client.get("/api/health").json()
        self.assertFalse(health["ok"])
        # 状態は作られない
        self.assertIsNone(self.client.get("/api/state", params={"session_id": "e"}).json()["state"])

    def test_handle_turn_exception_keeps_old_state(self):
        self.post_turn("x", text="1")

        def boom(state, request):
            raise RuntimeError("backend failed")

        self.server._handle_turn_override = boom
        data = self.post_turn("x", text="2")
        self.assertEqual(data["kind"], "error")
        self.assertIn("backend failed", data["text_md"])
        self.assertEqual(self.client.get("/api/state", params={"session_id": "x"}).json()["state"], {"n": 1, "last": "1"})

    def test_dev_stub_covers_all_kinds(self):
        self.server._handle_turn_override = None
        sys.path.insert(0, str(PLAYGROUND_DIR))
        import dev_stub

        dev_stub.DELAY_SEC = 0
        self.server.import_handle_turn = lambda: dev_stub.handle_turn
        kinds = set()
        for body in (
            {"text": "固有値って何ですか"},
            {"text": "1 2 3 / 2 5 3 / 1 0 8 の行列式を教えて"},
            {"answer": "3"},
            {"text": "逆行列を求めて"},
            {"text": "$\\begin{pmatrix}1&1\\\\4&1\\end{pmatrix}$ の固有値と固有ベクトル"},
            {"text": "おすすめの映画は？"},
            {"text": "error"},
        ):
            kinds.add(self.post_turn("stub", **body)["kind"])
        self.assertEqual(kinds, {"clarify", "answer", "check_result", "request_input", "confirm_matrix", "short", "error"})


class BookImageTest(PlaygroundServerTest):
    """教科書の図：images/ の外は読めない。"""

    def test_traversal_rejected(self):
        for path in ("../book_merged_fixed.md", "..%2F..%2F.env", "x/../../FIXES.md"):
            r = self.client.get(f"/api/book-images/{path}")
            self.assertEqual(r.status_code, 404, path)

    def test_unit_source_unknown_uid(self):
        r = self.client.get("/api/source", params={"uid": "V9999"})
        self.assertIn(r.status_code, (404, 500))


class EnvFileTest(unittest.TestCase):
    def test_load_env_file_does_not_override(self):
        import tempfile

        if TestClient is None:
            self.skipTest(_SKIP_REASON)
        server = load_server()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("# c\nPG_TEST_A=1\nexport PG_TEST_B='two'\nPG_TEST_C=x # note\nPATH=nope\n", encoding="utf-8")
            try:
                loaded = server.load_env_file(p)
                self.assertEqual(os.environ["PG_TEST_A"], "1")
                self.assertEqual(os.environ["PG_TEST_B"], "two")
                self.assertEqual(os.environ["PG_TEST_C"], "x")
                self.assertNotEqual(os.environ["PATH"], "nope")
                self.assertNotIn("PATH", loaded)
            finally:
                for k in ("PG_TEST_A", "PG_TEST_B", "PG_TEST_C"):
                    os.environ.pop(k, None)


if __name__ == "__main__":
    unittest.main()
