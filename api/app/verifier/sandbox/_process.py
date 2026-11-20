"""Run a child process with a wall-clock timeout and a hard cap on captured output."""

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from typing import IO

from app.verifier.sandbox.base import SandboxError, SandboxResult

_POLL_S = 0.02
_CHUNK = 64 * 1024


def _drain(stream: IO[bytes], buf: bytearray, cap: int, over: threading.Event) -> None:
    """Read ``stream`` to EOF, keeping at most ``cap`` bytes; flag ``over`` past the cap."""
    try:
        while True:
            chunk = stream.read1(_CHUNK) if hasattr(stream, "read1") else stream.read(_CHUNK)
            if not chunk:
                return
            room = cap - len(buf)
            if room > 0:
                buf += chunk[:room]
            if len(chunk) > room:
                over.set()
    except (OSError, ValueError):  # stream closed under us after a kill
        return


def _feed(stream: IO[bytes], data: bytes) -> None:
    try:
        stream.write(data)
    except (BrokenPipeError, OSError, ValueError):
        pass  # the child exited (or never started) without reading its stdin
    finally:
        with contextlib.suppress(OSError, ValueError):
            stream.close()


def _kill(proc: subprocess.Popen) -> None:
    if os.name == "posix":
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        proc.kill()


def run_capped(
    cmd: Sequence[str],
    *,
    stdin_data: bytes,
    timeout_s: float,
    max_output_bytes: int,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    on_kill: Callable[[], None] | None = None,
) -> SandboxResult:
    """Start ``cmd``, feed it ``stdin_data``, and collect stdout/stderr.

    The child is killed (``on_kill`` runs first, e.g. ``docker kill``) when the wall-clock
    ``timeout_s`` passes or when either stream exceeds ``max_output_bytes``.
    """
    kwargs: dict = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True  # so the kill reaches the whole process group
    else:
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    start = time.monotonic()
    try:
        proc = subprocess.Popen(  # noqa: S603 - argv list built by the sandbox, no shell
            list(cmd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            **kwargs,
        )
    except OSError as exc:
        raise SandboxError(f"could not start sandbox process {cmd[0]!r}: {exc}") from exc

    out, err = bytearray(), bytearray()
    over = threading.Event()
    threads = [
        threading.Thread(target=_drain, args=(proc.stdout, out, max_output_bytes, over)),
        threading.Thread(target=_drain, args=(proc.stderr, err, max_output_bytes, over)),
        threading.Thread(target=_feed, args=(proc.stdin, stdin_data)),
    ]
    for t in threads:
        t.daemon = True
        t.start()

    deadline = start + timeout_s
    timed_out = truncated = False
    while proc.poll() is None:
        if over.is_set():
            truncated = True
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        over.wait(_POLL_S)

    if timed_out or truncated:
        if on_kill is not None:
            with contextlib.suppress(Exception):
                on_kill()
        _kill(proc)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _kill(proc)
    for t in threads:
        t.join(timeout=2)
    for s in (proc.stdout, proc.stderr):
        with contextlib.suppress(OSError, ValueError):
            s.close()
    truncated = truncated or over.is_set()

    return SandboxResult(
        stdout=out.decode("utf-8", errors="replace"),
        stderr=err.decode("utf-8", errors="replace"),
        exit_code=proc.returncode,
        timed_out=timed_out,
        duration_ms=int((time.monotonic() - start) * 1000),
        output_truncated=truncated,
    )
