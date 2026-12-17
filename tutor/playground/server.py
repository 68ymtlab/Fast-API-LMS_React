"""tutor_v2 プレイグラウンド（ノートパソコンで設計を試すための小さなサーバ）。

- `POST /api/turn`  : 要求 JSON（＋ `session_id`）を `v2.turn.handle_turn(state, request)` に渡し、応答 JSON を返す。
                      会話の状態はセッションごとにメモリに持つ（再起動で消える）。
- `POST /api/turn_stream` : 同じ要求で、1行に1つの JSON（NDJSON）を順に返す。
                      途中は {"type": "stage", "label": "教科書を探しています", …}（進み具合）、
                      最後に {"type": "done", "response": 応答}。画面はこれで今どの段階かを出す。
- `POST /api/reset` : セッションの状態を消す。
- `GET  /api/state` : セッションの今の状態（デバッグ用）。
- `GET  /api/health`: バックエンドを読み込めるか。
- `GET  /`          : static/index.html（画面）。

`v2.turn` は最初の要求のときに読み込む（`tutor/core` を sys.path に入れる）。読み込みに失敗したとき
（バックエンドが未完成など）も画面は動き、応答は kind "error" で例外の文面を返す。

`PLAYGROUND_STUB=1` のときは `dev_stub.handle_turn`（固定の応答。画面の確認用）を使う。

契約: tutor_v2 の turn 契約（handle_turn(state, request) -> (response, new_state)）。
"""
from __future__ import annotations

import importlib
import inspect
import json
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

PLAYGROUND_DIR = Path(__file__).resolve().parent
TUTOR_DIR = PLAYGROUND_DIR.parent
CORE_DIR = TUTOR_DIR / "core"
STATIC_DIR = PLAYGROUND_DIR / "static"

HandleTurn = Callable[[dict, dict], tuple]


# ---------------------------------------------------------------- 環境変数

def load_env_file(path: Path) -> list[str]:
    """`KEY=VALUE` 形式の .env を読み、まだ設定されていない変数だけを入れる。入れた変数の名前を返す（値は出さない）。"""
    loaded: list[str] = []
    if not path.is_file():
        return loaded
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def setup_env() -> None:
    load_env_file(TUTOR_DIR / ".env")
    os.environ.setdefault("TUTOR_STAGE4_DIR", str(TUTOR_DIR / "data" / "stage4"))
    os.environ.setdefault("TUTOR_PROD_CFG", str(TUTOR_DIR / "config" / "production_pipeline.json"))
    if str(CORE_DIR) not in sys.path:
        sys.path.insert(0, str(CORE_DIR))


setup_env()


# ---------------------------------------------------------------- バックエンドの読み込み

# テストではここに差し替えの関数を入れる
_handle_turn_override: HandleTurn | None = None


def use_stub() -> bool:
    return os.environ.get("PLAYGROUND_STUB", "").strip() in ("1", "true", "yes")


def import_handle_turn() -> HandleTurn:
    """handle_turn を返す。失敗したら例外をそのまま上げる（呼び出し側で kind "error" にする）。"""
    if _handle_turn_override is not None:
        return _handle_turn_override
    if use_stub():
        if str(PLAYGROUND_DIR) not in sys.path:
            sys.path.insert(0, str(PLAYGROUND_DIR))
        return importlib.import_module("dev_stub").handle_turn
    # 失敗した読み込みは毎回やり直す（バックエンドが後から出来上がる場合のため）。成功した分は sys.modules に残る
    return importlib.import_module("v2.turn").handle_turn


def backend_name() -> str:
    if _handle_turn_override is not None:
        return "override"
    return "dev_stub" if use_stub() else "v2.turn"


def error_response(message: str, detail: str | None = None) -> dict:
    return {
        "kind": "error",
        "text_md": message,
        "echo": None,
        "steps": [],
        "options": [],
        "allow_free_text": True,
        "check_question": None,
        "chips": [],
        "citations": [],
        "notice": None,
        "debug": {"route": "other", "error": message, "traceback": detail, "char_count": 0, "timings_ms": {}},
    }


# ---------------------------------------------------------------- セッション

_sessions: dict[str, dict] = {}
_turn_counts: dict[str, int] = {}
_session_locks: dict[str, threading.Lock] = {}
_global_lock = threading.Lock()


def _lock_for(session_id: str) -> threading.Lock:
    with _global_lock:
        return _session_locks.setdefault(session_id, threading.Lock())


REQUEST_KEYS = ("text", "choice_id", "matrix", "answer")


def normalize_request(body: dict) -> dict:
    req = {k: body.get(k) for k in REQUEST_KEYS}
    req["text"] = req["text"] or ""
    # 契約にない項目も、バックエンドの試験用にそのまま渡す（session_id は除く）
    for k, v in body.items():
        if k not in req and k != "session_id":
            req[k] = v
    return req


# ---------------------------------------------------------------- アプリ

app = FastAPI(title="tutor_v2 playground")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/api/health")
def health() -> dict:
    try:
        import_handle_turn()
        ok, err = True, None
    except Exception as e:  # noqa: BLE001
        ok, err = False, f"{type(e).__name__}: {e}"
    return {"ok": ok, "backend": backend_name(), "error": err, "sessions": len(_sessions)}


def _run_turn(body: dict, on_progress=None) -> dict:
    """1ターンを処理して、画面に返す応答（_meta つき）を返す。on_progress は段階の知らせを受け取る関数。"""
    session_id = str(body.get("session_id") or "default")
    request = normalize_request(body)
    t0 = time.perf_counter()
    with _lock_for(session_id):
        try:
            handle_turn = import_handle_turn()
        except Exception as e:  # noqa: BLE001
            resp = error_response(
                f"バックエンド（{backend_name()}）を読み込めませんでした: `{type(e).__name__}: {e}`",
                traceback.format_exc(),
            )
            return _with_meta(resp, session_id, t0)
        state = _sessions.get(session_id) or {}
        try:
            if on_progress is not None and _accepts_progress(handle_turn):
                response, new_state = handle_turn(state, request, on_progress=on_progress)
            else:
                response, new_state = handle_turn(state, request)
        except Exception as e:  # noqa: BLE001
            resp = error_response(f"処理中にエラーが起きました: `{type(e).__name__}: {e}`", traceback.format_exc())
            return _with_meta(resp, session_id, t0)
        _sessions[session_id] = jsonable_encoder(new_state) if new_state is not None else {}
        _turn_counts[session_id] = _turn_counts.get(session_id, 0) + 1
        return _with_meta(jsonable_encoder(response), session_id, t0)


def _accepts_progress(fn) -> bool:
    try:
        return "on_progress" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


@app.post("/api/turn")
def turn(body: dict) -> JSONResponse:
    return JSONResponse(_run_turn(body))


@app.post("/api/turn_stream")
def turn_stream(body: dict) -> StreamingResponse:
    """進み具合を流しながら1ターンを処理する（NDJSON）。処理は別スレッドで行い、知らせを順に送る。"""
    q: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            resp = _run_turn(body, on_progress=lambda ev: q.put(ev))
        except Exception as e:  # noqa: BLE001
            resp = error_response(f"処理中にエラーが起きました: `{type(e).__name__}: {e}`", traceback.format_exc())
        q.put({"type": "done", "response": resp})

    threading.Thread(target=work, daemon=True).start()

    def lines():
        while True:
            ev = q.get()
            yield json.dumps(jsonable_encoder(ev), ensure_ascii=False) + "\n"
            if ev.get("type") == "done":
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _with_meta(resp: Any, session_id: str, t0: float) -> dict:
    if not isinstance(resp, dict):
        resp = error_response(f"応答が dict ではありません: {type(resp).__name__}")
    resp = dict(resp)
    resp["_meta"] = {
        "session_id": session_id,
        "turn": _turn_counts.get(session_id, 0),
        "server_ms": round((time.perf_counter() - t0) * 1000),
        "backend": backend_name(),
    }
    return resp


@app.get("/api/source")
def source(uid: str | None = None, line: int | None = None, label: str | None = None) -> JSONResponse:
    """出典の本文。uid（338塊）があれば塊の本文（例題なら解答も）、無ければ教科書 Markdown の該当行のまわり。"""
    try:
        setup_env()
        if uid:
            from v2.units import passage as unit_passage

            return JSONResponse(unit_passage(uid))
        if line is None:
            return JSONResponse({"error": "uid か line が必要です"}, status_code=400)
        from v2.source import passage

        return JSONResponse(passage(line, label or None))
    except KeyError as e:
        return JSONResponse({"error": f"塊が見つかりません: {e}"}, status_code=404)
    except FileNotFoundError as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=500)


@app.get("/api/book-images/{path:path}")
def book_image(path: str):
    """教科書の図（研究側の docs/lms/線形代数/images/ から読む。リポジトリには入れない）。"""
    base = Path(os.environ.get("TUTOR_BOOK_DIR") or (TUTOR_DIR / "data" / "book"))
    root = (base / "images").resolve()
    p = (root / path).resolve()
    if root not in p.parents or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".svg") or not p.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(p)


@app.post("/api/reset")
def reset(body: dict | None = None) -> dict:
    session_id = str((body or {}).get("session_id") or "default")
    with _lock_for(session_id):
        existed = session_id in _sessions
        _sessions.pop(session_id, None)
        _turn_counts.pop(session_id, None)
    return {"ok": True, "session_id": session_id, "cleared": existed}


@app.get("/api/state")
def get_state(session_id: str = "default") -> dict:
    return {"session_id": session_id, "turn": _turn_counts.get(session_id, 0), "state": _sessions.get(session_id)}
