"""Development sandbox: run the program in a fresh, isolated interpreter on this machine.

BEST-EFFORT ONLY - NOT A SECURITY BOUNDARY. Use it for local development and tests, where
the code comes from our own prompts. Production must use :class:`DockerSandbox`.

What it does:

* runs the API's own interpreter (``sys.executable``, i.e. the venv with numpy/sympy/scipy)
  with ``-I`` (no user site, no ``PYTHON*`` env vars, script dir not on ``sys.path``),
  ``-B`` (no ``.pyc`` writes) and ``-X utf8``;
* passes an **empty environment**, so no API keys or tokens are visible to the program;
* uses a fresh temp working directory that is deleted afterwards;
* enforces a wall-clock timeout and a per-stream output cap in the parent (the child is
  killed when either trips);
* runs ``_bootstrap.py`` first, which installs an audit hook blocking network, process
  creation, writes outside the temp dir, reads outside the interpreter tree, and raw ctypes;
* on Linux/macOS the bootstrap also sets ``RLIMIT_AS`` (``mem_mb``), ``RLIMIT_CPU``,
  ``RLIMIT_NPROC=0`` and ``RLIMIT_FSIZE``.

Known gaps: on **Windows there are no memory or CPU limits** (no ``resource`` module; a Job
Object would be needed), so a program can allocate until the wall-clock timeout kills it.
Audit hooks run in the same process as the untrusted code and can be subverted by a
determined program. The program can read the Python install tree (stdlib, site-packages).
"""

import shutil
import sys
import tempfile
from pathlib import Path

from app.verifier.sandbox._process import run_capped
from app.verifier.sandbox.base import (
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_MEM_MB,
    DEFAULT_TIMEOUT_S,
    SandboxResult,
)

BOOTSTRAP_PATH = Path(__file__).with_name("_bootstrap.py")


class LocalSubprocessSandbox:
    def __init__(
        self,
        *,
        python: str | None = None,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    ) -> None:
        self.python = python or sys.executable
        self.max_output_bytes = max_output_bytes

    def command(self, workdir: str, timeout_s: float, mem_mb: int) -> list[str]:
        cpu_s = max(1, int(timeout_s) + 1)
        return [
            self.python,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(BOOTSTRAP_PATH),
            workdir,
            str(mem_mb),
            str(cpu_s),
        ]

    def run(
        self,
        code: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        mem_mb: int = DEFAULT_MEM_MB,
    ) -> SandboxResult:
        workdir = tempfile.mkdtemp(prefix="marginalia-verifier-")
        try:
            return run_capped(
                self.command(workdir, timeout_s, mem_mb),
                stdin_data=code.encode("utf-8"),
                timeout_s=timeout_s,
                max_output_bytes=self.max_output_bytes,
                cwd=workdir,
                env={},
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
