"""Run LLM-written sympy code in a subprocess (TIR method, design 5.6).

- separate interpreter in isolated mode (``python -I -B``) in an empty temporary directory
- wall-clock timeout (default 10 s) and a CPU-time rlimit
- network: macOS ``sandbox-exec`` profile denying network and writes outside the temp dir;
  Linux ``unshare -rn`` when it works; in every case the socket module is disabled by a prelude
- minimal environment (no API keys or tokens are passed to the child)
Only what the program prints counts as its answer.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from functools import lru_cache

PRELUDE = '''\
import socket as _socket
def _no_network(*_a, **_k):
    raise OSError("network access is disabled in the evaluation sandbox")
_socket.socket = _no_network
_socket.create_connection = _no_network
_socket.getaddrinfo = _no_network
del _socket, _no_network
'''


def _limits(cpu_s: int):
    def _apply() -> None:  # pragma: no cover - runs in the child
        try:
            import resource

            resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
            resource.setrlimit(resource.RLIMIT_FSIZE, (10_000_000, 10_000_000))
        except Exception:  # noqa: BLE001
            pass

    return _apply


@lru_cache(maxsize=1)
def _isolation_mode() -> str:
    if platform.system() == "Darwin" and os.path.exists("/usr/bin/sandbox-exec"):
        try:
            r = subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)", "/usr/bin/true"],
                               capture_output=True, timeout=10)
            if r.returncode == 0:
                return "sandbox-exec"
        except Exception:  # noqa: BLE001
            pass
    if platform.system() == "Linux" and shutil.which("unshare"):
        try:
            r = subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=10)
            if r.returncode == 0:
                return "unshare"
        except Exception:  # noqa: BLE001
            pass
    return "socket-patch-only"


def run_python(code: str, timeout_s: float = 10.0) -> dict:
    """Execute ``code``; returns stdout, stderr (truncated), returncode, timed_out, elapsed_ms, isolation."""
    mode = _isolation_mode()
    with tempfile.TemporaryDirectory(prefix="calc_tir_") as tmp:
        path = os.path.join(tmp, "main.py")
        with open(path, "w", encoding="utf-8") as f:
            f.write(PRELUDE + "\n" + code)
        cmd = [sys.executable, "-I", "-B", path]
        if mode == "sandbox-exec":
            real_tmp = os.path.realpath(tmp)
            profile = (
                "(version 1)(allow default)(deny network*)"
                "(deny file-write*)"
                f'(allow file-write* (subpath "{real_tmp}") (literal "/dev/null") (subpath "/dev/fd"))'
            )
            cmd = ["/usr/bin/sandbox-exec", "-p", profile] + cmd
        elif mode == "unshare":
            cmd = ["unshare", "-rn"] + cmd
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
        t0 = time.perf_counter()
        timed_out = False
        try:
            r = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, text=True, timeout=timeout_s,
                               preexec_fn=_limits(int(timeout_s) + 1) if os.name == "posix" else None)
            stdout, stderr, rc = r.stdout, r.stderr, r.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr, rc = "timeout", -9
    return {
        "stdout": stdout[-8000:],
        "stderr": stderr[-2000:],
        "returncode": rc,
        "timed_out": timed_out,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        "isolation": mode,
    }
