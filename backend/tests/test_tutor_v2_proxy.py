"""チューター v2 の中継（/tutor/message の v2 の項目、/tutor/message_stream、/tutor/event）のテスト（ネットワーク不要）。"""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("SECRET_KEY", "test-key")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/x")

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.core.security import get_current_active_user  # noqa: E402
from api.core.tutor_errors import register_tutor_error_handler  # noqa: E402
from api.db.session import get_db  # noqa: E402
from api.routers import tutor_router  # noqa: E402

REAL_ASYNC_CLIENT = httpx.AsyncClient
USER = SimpleNamespace(id=5)


def _app():
    app = FastAPI()
    register_tutor_error_handler(app)
    app.include_router(tutor_router.tutor_router)
    app.dependency_overrides[get_current_active_user] = lambda: USER
    app.dependency_overrides[get_db] = lambda: None
    return app


class V2ProxyTests(unittest.TestCase):
    def setUp(self):
        self.seen = []
        os.environ["TUTOR_RELATED_QUESTIONS"] = "0"

        async def no_evidence(*a, **kw):  # 学習履歴の取り出し（DB）は使わない
            return []
        p = patch.object(tutor_router, "_recent_tutor_evidence", no_evidence)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        os.environ.pop("TUTOR_RELATED_QUESTIONS", None)

    def _client(self, handler):
        def wrapped(request):
            self.seen.append(request)
            return handler(request)
        transport = httpx.MockTransport(wrapped)
        p = patch.object(tutor_router.httpx, "AsyncClient", lambda **kw: REAL_ASYNC_CLIENT(transport=transport, **kw))
        p.start()
        self.addCleanup(p.stop)
        return TestClient(_app())

    def test_message_keeps_v2_fields_and_forwards_matrix_answer_prefs(self):
        v2 = {"kind": "answer", "text_md": "答え", "steps": [{"label": "1行目"}], "figures": [], "grounding": "textbook"}
        c = self._client(lambda r: httpx.Response(200, json={"reply": "答え", "state": {"phase": "idle"}, "v2": v2}))
        r = c.post("/tutor/message", json={"matrix": {"name": "A", "rows": [["1", "2"], ["3", "4"]], "operation": "det"},
                                           "prefs": {"inline_figures": False}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["v2"], v2)  # 応答の型で捨てられない
        sent = json.loads(self.seen[0].content)
        self.assertEqual(sent["matrix"]["operation"], "det")
        self.assertEqual(sent["prefs"], {"inline_figures": False})
        r = c.post("/tutor/message", json={"answer": "-2"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(self.seen[1].content)["answer"], "-2")

    def test_empty_message_is_rejected(self):
        c = self._client(lambda r: httpx.Response(200, json={}))
        self.assertEqual(c.post("/tutor/message", json={}).status_code, 400)

    def test_stream_relays_stages_and_done(self):
        lines = [{"type": "stage", "key": "retrieval", "label": "教科書を探しています"},
                 {"type": "draft", "attempt": 0, "text": "下書き"},
                 {"type": "done", "response": {"reply": "答え", "state": {}, "v2": {"kind": "answer"}}}]
        body = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines)
        c = self._client(lambda r: httpx.Response(200, text=body, headers={"content-type": "application/x-ndjson"}))
        r = c.post("/tutor/message_stream", json={"text": "固有値って何"} | {"context": None})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("x-accel-buffering"), "no")
        got = [json.loads(x) for x in r.text.splitlines() if x.strip()]
        self.assertEqual([g["type"] for g in got], ["stage", "draft", "done"])
        self.assertEqual(got[-1]["response"]["v2"]["kind"], "answer")
        self.assertEqual(self.seen[0].url.path, "/session/message_stream")

    def test_stream_error_line_uses_same_codes_as_message(self):
        body = json.dumps({"type": "error", "status": 503, "code": "llm_unavailable", "detail": "メンテナンス中です",
                           "retry_after_sec": 20}, ensure_ascii=False) + "\n"
        c = self._client(lambda r: httpx.Response(200, text=body))
        r = c.post("/tutor/message_stream", json={"choice_id": "next_hint"})
        last = json.loads(r.text.splitlines()[-1])
        self.assertEqual((last["type"], last["status"], last["code"]), ("error", 503, "llm_unavailable"))

    def test_stream_upstream_error_before_streaming(self):
        c = self._client(lambda r: httpx.Response(429, json={"detail": "前の質問に回答中です。", "code": "busy"}))
        r = c.post("/tutor/message_stream", json={"text": "x"} | {"context": None})
        self.assertEqual((r.status_code, r.json()["code"]), (429, "busy"))

    def test_event_is_forwarded(self):
        c = self._client(lambda r: httpx.Response(200, json={"ok": True}))
        r = c.post("/tutor/event", json={"event": "understanding", "payload": {"level": "partial"}, "turn_id": 12})
        self.assertEqual(r.json(), {"ok": True})
        self.assertEqual(json.loads(self.seen[0].content)["payload"], {"level": "partial"})
        self.assertEqual(c.post("/tutor/event", json={"event": "Bad!"}).status_code, 422)

    def test_book_image_is_relayed(self):
        c = self._client(lambda r: httpx.Response(200, content=b"PNG", headers={"content-type": "image/png"}))
        r = c.get("/tutor/book-images/%E7%AC%AC3%E5%9B%9E/fig_01.png")  # 画面は encodeURI したパスを送る
        self.assertEqual((r.status_code, r.content), (200, b"PNG"))
        self.assertEqual(self.seen[0].url.raw_path.decode(), "/session/book-images/%E7%AC%AC3%E5%9B%9E/fig_01.png")
        self.assertEqual(self.seen[0].headers["x-student-id"], "5")

    def test_book_image_path_cannot_reach_other_endpoints(self):
        c = self._client(lambda r: httpx.Response(200, json={"turns": []}))
        for bad in (
            "..%2F..%2Fadmin%2Fexperiment_export%3Fstudent_ids%3D1,2",
            "..%2Fadmin%2Fstats%3Fx%3D.png",
            "%2E%2E%2F%2E%2E%2Fhealth%23.png",
            "a/../../admin/settings.png",
            "a/%2E/b.png",
            "a//b.png",
            "fig%3F.png",
            "fig%2523.png",
            "fig%5C..%5Cb.png",
            "fig%0A.png",
            "fig.txt",
        ):
            self.assertEqual(c.get(f"/tutor/book-images/{bad}").status_code, 404, bad)
        self.assertEqual(self.seen, [])  # 形の違うパスは tutor に送らない
        self.assertFalse(tutor_router._book_image_path_ok("fig.png\n"))  # 末尾の改行（クライアントが落とすので直接）

    def test_aux_figure_is_relayed_as_html(self):
        html = "<!doctype html><svg></svg><script>1</script>"
        c = self._client(lambda r: httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"}))
        r = c.get("/tutor/aux-figures/S26-1")
        self.assertEqual((r.status_code, r.text), (200, html))
        self.assertTrue(r.headers["content-type"].startswith("text/html"))
        self.assertEqual(r.headers["cache-control"], "private, max-age=3600")
        self.assertEqual(self.seen[0].url.path, "/session/aux-figures/S26-1")
        self.assertEqual(self.seen[0].headers["x-student-id"], "5")

    def test_aux_figure_bad_id_or_missing_is_404(self):
        c = self._client(lambda r: httpx.Response(404, json={"detail": "not found"}))
        for bad in ("F28", "S26-12", "S2-1", "s26-1", "S26-1.html", "S26-1%0A", "S２６-1"):
            self.assertEqual(c.get(f"/tutor/aux-figures/{bad}").status_code, 404, bad)
        self.assertEqual(self.seen, [])  # 形の違う id は tutor に送らない
        self.assertEqual(c.get("/tutor/aux-figures/S99-9").status_code, 404)
        self.assertEqual(len(self.seen), 1)

    def test_aux_figure_tutor_down_is_502(self):
        def down(request):
            raise httpx.ConnectError("down")
        r = self._client(down).get("/tutor/aux-figures/S26-1")
        self.assertEqual((r.status_code, r.json()["code"]), (502, "tutor_unavailable"))


if __name__ == "__main__":
    unittest.main()
