"""LMS のチューターのサービス（tutor/app/main.py）を、チューター v2 で動かしたときのテスト。

LLM・検索・データベースは使わない（v2 には偽の LLM と検索器を差し込み、保存はメモリのみ）。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "core"))
sys.path.insert(0, str(HERE.parents[0] / "app"))

os.environ["TUTOR_ENGINE"] = "v2"
os.environ.pop("TUTOR_DATABASE_URL", None)

try:
    from fastapi.testclient import TestClient
    import main  # noqa: E402  tutor/app/main.py
    import v2_adapter as V2A  # noqa: E402
    _IMPORT_ERROR = ""
except Exception as exc:  # noqa: BLE001 - サービスの依存が無い環境では飛ばす
    _IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

from test_v2_turn import FakeLLM, FakeSearcher, classify_json, deps  # noqa: E402
from v2 import turn as v2turn  # noqa: E402

GOOD = "固有ベクトルは、行列をかけても向きが変わらないベクトルです。[1]"


@unittest.skipIf(bool(_IMPORT_ERROR), f"サービスを読み込めない: {_IMPORT_ERROR}")
class V2ServiceTests(unittest.TestCase):
    def setUp(self):
        self.llm = FakeLLM(classify=classify_json(goal="image", topic="固有ベクトル"), answer_concept=GOOD,
                           calc_explain="{{A}} を計算します。答えは {{answer}} です。")
        v2turn.configure(deps(self.llm, FakeSearcher(split=False)))
        V2A._configured = True  # 本物の部品を作らせない
        main.manager._searcher = object()  # 前の版の検索器の読み込み（warmup）は飛ばす
        main.manager._entries.clear()
        # LLM サーバーの疎通確認はしない
        self.patches = [mock.patch.object(main.llm_status, "refresh", lambda: None),
                        mock.patch.object(main.llm_status, "check", lambda: None),
                        mock.patch.object(main.llm_status, "probe_now", lambda: (False, "test"))]
        for p in self.patches:
            p.start()
        self.client = TestClient(main.app)
        self.h = {"X-Student-Id": "7"}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        main.llm_status.record_success()
        v2turn.configure(None)
        V2A._configured = False

    def post(self, **body):
        r = self.client.post("/session/message", json=body, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_concept_question_returns_v2_and_legacy_fields(self):
        d = self.post(text="固有ベクトルってどういう意味？")
        self.assertEqual(d["v2"]["kind"], "answer")
        self.assertNotIn("debug", d["v2"])  # debug は画面に返さない
        self.assertIn("固有ベクトル", d["reply"])  # 前の版の画面でも読める
        self.assertEqual(d["state"]["engine"], "v2")

    def test_matrix_and_check_answer(self):
        d = self.post(matrix={"name": "A", "rows": [["1", "2"], ["3", "4"]], "operation": "det"})
        self.assertEqual(d["v2"]["kind"], "answer")
        self.assertTrue(d["v2"]["steps"])
        self.assertIn("1.", d["reply"])  # 手順は前の版の画面向けにも文に足す
        cq = d["v2"]["check_question"]
        self.assertIsNotNone(cq)
        d2 = self.post(answer="0")
        self.assertEqual(d2["v2"]["kind"], "check_result")

    def test_stream_sends_stages_drafts_then_done(self):
        r = self.client.post("/session/message_stream", json={"text": "固有ベクトルってどういう意味？"}, headers=self.h)
        self.assertEqual(r.status_code, 200)
        evs = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        types = [e["type"] for e in evs]
        self.assertIn("stage", types)
        self.assertIn("draft", types)
        self.assertEqual(types[-1], "done")
        self.assertEqual(evs[-1]["response"]["v2"]["kind"], "answer")

    def test_llm_down_becomes_503_llm_unavailable(self):
        import httpx
        import openai

        boom = openai.APIConnectionError(request=httpx.Request("POST", "http://llm.invalid/v1/chat/completions"))
        v2turn.configure(deps(FakeLLM(classify=boom), FakeSearcher()))
        r = self.client.post("/session/message", json={"text": "固有値って何"}, headers=self.h)
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["code"], "llm_unavailable")
        # ストリームでも同じ知らせが最後に届く
        main.llm_status.record_success()
        r = self.client.post("/session/message_stream", json={"text": "固有値って何"}, headers=self.h)
        last = json.loads([x for x in r.text.splitlines() if x.strip()][-1])
        self.assertEqual((last["type"], last.get("code")), ("error", "llm_unavailable"))

    def test_empty_request_is_rejected(self):
        r = self.client.post("/session/message", json={}, headers=self.h)
        self.assertEqual(r.status_code, 400)

    def test_event_and_source_endpoints_exist(self):
        r = self.client.post("/session/event", json={"event": "understanding", "payload": {"level": "yes"}}, headers=self.h)
        self.assertEqual(r.status_code, 200)  # 保存はオフなので ok=False
        r = self.client.post("/session/event", json={"event": "Bad Event!"}, headers=self.h)
        self.assertEqual(r.status_code, 422)
        r = self.client.get("/session/book-images/../../etc/passwd", headers=self.h)
        self.assertEqual(r.status_code, 404)

    def test_aux_figure_serves_only_known_figures(self):
        import tempfile
        from v2 import auxfig as AX

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "html").mkdir()
            (root / "anchors.json").write_text(json.dumps({"figures": {"S91-1": {"uids": ["Q1"], "title": "t"}}}), encoding="utf-8")
            (root / "html" / "S91-1.html").write_text("<!doctype html><p>fig</p>", encoding="utf-8")
            (root / "html" / "S92-1.html").write_text("<!doctype html><p>not in table</p>", encoding="utf-8")
            import hashlib
            (root / "checked.json").write_text(json.dumps({"figures": {"S91-1": {
                "sha256": hashlib.sha256((root / "html" / "S91-1.html").read_bytes()).hexdigest()}}}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TUTOR_AUX_FIGS_DIR": tmp}):
                AX.reload()
                try:
                    r = self.client.get("/session/aux-figures/S91-1", headers=self.h)
                    self.assertEqual(r.status_code, 200)
                    self.assertIn("text/html", r.headers["content-type"])
                    self.assertIn("fig", r.text)
                    for bad in ("S92-1", "S99-1", "anchors.json", "..%2Fanchors.json"):
                        self.assertEqual(self.client.get(f"/session/aux-figures/{bad}", headers=self.h).status_code, 404, bad)
                    self.assertIn(self.client.get("/session/aux-figures/S91-1").status_code, (401, 403, 422))  # トークン必須
                finally:
                    AX.reload()


class AdapterStateTests(unittest.TestCase):
    @unittest.skipIf(bool(_IMPORT_ERROR), f"サービスを読み込めない: {_IMPORT_ERROR}")
    def test_restore_keeps_only_long_term_state_for_new_conversation(self):
        saved = V2A.export({"turn": 3, "pending": {"type": "clarify"}, "check_q": {"id": "x"}, "gaps": [{"question": "q"}]})
        self.assertEqual(V2A.restore(saved, continue_conversation=True)["turn"], 3)
        fresh = V2A.restore(saved, continue_conversation=False)
        self.assertEqual(fresh, {"gaps": [{"question": "q"}]})
        self.assertEqual(V2A.restore({"phase": "idle"}, continue_conversation=True), {})  # 前の版の状態は捨てる


if __name__ == "__main__":
    unittest.main()
