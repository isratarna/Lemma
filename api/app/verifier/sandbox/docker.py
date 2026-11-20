"""Production sandbox: one throwaway container per run.

The container runs the image built from ``api/sandbox/Dockerfile`` (python slim + pinned
numpy/sympy/scipy) with no network, a read-only root filesystem, a small ``noexec`` tmpfs
as the only writable place, memory/CPU/pids limits, all capabilities dropped,
``no-new-privileges``, and an unprivileged user. The same audit-hook bootstrap as the local
sandbox runs inside as defence in depth; it is passed with ``python -c`` so the image never
drifts from the code, and the program arrives on stdin, so nothing is mounted.

The container boundary is what we rely on here. Remaining risks are those of the host's
container runtime (kernel exploits); for stronger isolation run the same image under gVisor
(``runtime="runsc"``) or a microVM.
"""

import math
import shutil
import subprocess
import uuid

from app.verifier.sandbox._process import run_capped
from app.verifier.sandbox.base import (
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_MEM_MB,
    DEFAULT_TIMEOUT_S,
    SandboxError,
    SandboxResult,
)
from app.verifier.sandbox.local import BOOTSTRAP_PATH

DEFAULT_IMAGE = "marginalia-verifier:1"
WORKDIR = "/tmp"  # noqa: S108 - a tmpfs inside the container, not the host's /tmp


class DockerSandbox:
    def __init__(
        self,
        *,
        image: str = DEFAULT_IMAGE,
        docker: str = "docker",
        cpus: float = 1.0,
        pids_limit: int = 64,
        tmpfs_mb: int = 64,
        user: str = "nobody",
        runtime: str | None = None,
        startup_grace_s: float = 5.0,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    ) -> None:
        self.image = image
        self.docker = docker
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.tmpfs_mb = tmpfs_mb
        self.user = user
        self.runtime = runtime
        self.startup_grace_s = startup_grace_s
        self.max_output_bytes = max_output_bytes
        self._bootstrap_src = BOOTSTRAP_PATH.read_text(encoding="utf-8")

    @staticmethod
    def available(docker: str = "docker") -> bool:
        """True when the docker CLI exists and can reach a daemon."""
        exe = shutil.which(docker)
        if exe is None:
            return False
        try:
            res = subprocess.run(  # noqa: S603 - fixed argv
                [exe, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return res.returncode == 0

    def command(self, *, name: str, timeout_s: float, mem_mb: int) -> list[str]:
        cpu_s = max(1, math.ceil(timeout_s) + 1)
        cmd = [
            self.docker,
            "run",
            "--rm",
            "-i",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--memory",
            f"{mem_mb}m",
            "--memory-swap",
            f"{mem_mb}m",
            "--cpus",
            f"{self.cpus:g}",
            "--pids-limit",
            str(self.pids_limit),
            "--user",
            self.user,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--tmpfs",
            f"{WORKDIR}:rw,noexec,nosuid,nodev,size={self.tmpfs_mb}m",
            "--workdir",
            WORKDIR,
            "--ulimit",
            f"cpu={cpu_s}:{cpu_s}",
            "--ulimit",
            "nofile=64:64",
            "--ulimit",
            "core=0:0",
        ]
        if self.runtime:
            cmd += ["--runtime", self.runtime]
        cmd += [
            self.image,
            "python",
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            self._bootstrap_src,
            WORKDIR,
            str(mem_mb),
            str(cpu_s),
        ]
        return cmd

    def run(
        self,
        code: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        mem_mb: int = DEFAULT_MEM_MB,
    ) -> SandboxResult:
        exe = shutil.which(self.docker)
        if exe is None:
            raise SandboxError(f"docker binary {self.docker!r} not found on PATH")
        name = f"marginalia-verifier-{uuid.uuid4().hex[:12]}"
        cmd = self.command(name=name, timeout_s=timeout_s, mem_mb=mem_mb)
        cmd[0] = exe

        def _kill_container() -> None:
            subprocess.run(  # noqa: S603 - fixed argv
                [exe, "kill", name], capture_output=True, timeout=10, check=False
            )

        result = run_capped(
            cmd,
            stdin_data=code.encode("utf-8"),
            # Container start-up is not the program's fault; give it a fixed grace period.
            timeout_s=timeout_s + self.startup_grace_s,
            max_output_bytes=self.max_output_bytes,
            # The docker CLI needs its own env (DOCKER_HOST etc.); the container gets none.
            env=None,
            on_kill=_kill_container,
        )
        # 125 = docker itself failed (bad flags, image missing, daemon down).
        if result.exit_code == 125 and not result.stdout:
            raise SandboxError(f"docker run failed: {result.stderr.strip()[:500]}")
        return result
