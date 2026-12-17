"""計算を別プロセスで行い、時間を超えたらそのプロセスを止める（engine.compute が使う）。

- 子プロセスは `python -m calc._worker` で起動し、標準入出力で1行の JSON をやりとりする
  （multiprocessing の spawn と違い、親の __main__ を読み直さない）。
- プロセスは使い回す。時間を超えたプロセスだけ kill し、次の呼び出しで新しく起動する。
- signal を使わないので、FastAPI のスレッドから呼んでよい。POSIX（Linux・macOS）を前提とする（select）。
"""
from __future__ import annotations

import atexit
import json
import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

CORE_DIR = str(Path(__file__).resolve().parents[1])
STARTUP_TIMEOUT_S = 60.0


class _Proc:
    def __init__(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = CORE_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        self.p = subprocess.Popen(
            [sys.executable, "-m", "calc._worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None,
            cwd=CORE_DIR, env=env, text=True, encoding="utf-8", bufsize=1,
        )
        line = self._readline(STARTUP_TIMEOUT_S)
        if line is None or line.strip() != "READY":
            self.kill()
            raise RuntimeError(f"calc worker did not start: {line!r}")

    def _readline(self, timeout: float):
        ready, _, _ = select.select([self.p.stdout], [], [], max(timeout, 0.0))
        if not ready:
            return None
        line = self.p.stdout.readline()
        return line if line else ""

    def call(self, task: str, payload: dict, timeout: float):
        self.p.stdin.write(json.dumps({"task": task, "payload": payload}, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        line = self._readline(timeout)
        if line is None:
            return "timeout", None
        if line == "":
            return "crashed", f"worker exited ({self.p.poll()})"
        msg = json.loads(line)
        if msg.get("ok"):
            return "ok", msg["result"]
        return "error", msg.get("error", "")

    def alive(self) -> bool:
        return self.p.poll() is None

    def kill(self) -> None:
        try:
            self.p.kill()
            self.p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        for f in (self.p.stdin, self.p.stdout):
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass


class WorkerPool:
    def __init__(self, max_workers: int | None = None) -> None:
        self.max_workers = max_workers or int(os.environ.get("TUTOR_CALC_WORKERS", "2"))
        self._idle: list[_Proc] = []
        self._count = 0
        self._cv = threading.Condition()

    def _acquire(self, wait_s: float) -> _Proc | None:
        deadline = time.monotonic() + wait_s
        with self._cv:
            while True:
                while self._idle:
                    w = self._idle.pop()
                    if w.alive():
                        return w
                    self._count -= 1
                if self._count < self.max_workers:
                    self._count += 1
                    break
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)
        try:
            return _Proc()
        except Exception:
            with self._cv:
                self._count -= 1
                self._cv.notify()
            raise

    def _release(self, w: _Proc, ok: bool) -> None:
        with self._cv:
            if ok and w.alive():
                self._idle.append(w)
            else:
                w.kill()
                self._count -= 1
            self._cv.notify()

    def run(self, task: str, payload: dict, timeout_s: float):
        """(status, result)。status は ok / timeout / crashed / error / busy。"""
        try:
            w = self._acquire(wait_s=timeout_s + 5.0)
        except Exception as exc:  # noqa: BLE001
            return "crashed", str(exc)
        if w is None:
            return "busy", "all calc workers are busy"
        try:
            status, result = w.call(task, payload, timeout_s)
        except Exception as exc:  # noqa: BLE001
            self._release(w, ok=False)
            return "crashed", str(exc)
        self._release(w, ok=status in ("ok", "error"))
        return status, result

    def warm_up(self) -> None:
        w = self._acquire(wait_s=STARTUP_TIMEOUT_S)
        if w is not None:
            self._release(w, ok=True)

    def shutdown(self) -> None:
        with self._cv:
            for w in self._idle:
                w.kill()
            self._count -= len(self._idle)
            self._idle.clear()


POOL = WorkerPool()
atexit.register(POOL.shutdown)


# ---------------------------------------------------------------------------
# 子プロセスの側
# ---------------------------------------------------------------------------

def _task_compute(payload: dict) -> dict:
    from calc.engine import compute_direct
    from calc.schema import ExtractedProblem

    p = ExtractedProblem.model_validate(payload["problem"])
    return compute_direct(p, max_size=int(payload.get("max_size", 6))).model_dump()


def _task_sleep_for_test(payload: dict) -> dict:
    time.sleep(float(payload.get("seconds", 30)))
    return {}


TASKS = {"compute": _task_compute, "sleep_for_test": _task_sleep_for_test}


def main() -> None:
    out = sys.stdout
    sys.stdout = sys.stderr          # 計算中の print が応答を壊さないように
    import calc.engine  # noqa: F401  sympy を先に読み込む
    out.write("READY\n")
    out.flush()
    for line in sys.stdin:
        try:
            msg = json.loads(line)
            result = TASKS[msg["task"]](msg.get("payload") or {})
            out.write(json.dumps({"ok": True, "result": result}, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            out.write(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
