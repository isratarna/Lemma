"""Sandbox interface shared by the local (dev) and Docker (production) runners."""

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

DEFAULT_TIMEOUT_S = 10.0
DEFAULT_MEM_MB = 512
DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024


class SandboxResult(BaseModel):
    """What one sandboxed run produced.

    ``exit_code`` is the child's exit status (non-zero for an uncaught exception, negative
    or platform-specific when the parent killed it). ``timed_out`` means the wall-clock
    timeout fired; ``output_truncated`` means stdout or stderr went over the output cap, in
    which case the child was killed and the stream was cut at the cap.
    """

    model_config = ConfigDict(frozen=True)

    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool = False
    duration_ms: int = 0
    output_truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.output_truncated


class SandboxError(RuntimeError):
    """The sandbox itself could not run (e.g. the docker binary or image is missing)."""


@runtime_checkable
class Sandbox(Protocol):
    def run(
        self,
        code: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        mem_mb: int = DEFAULT_MEM_MB,
    ) -> SandboxResult: ...
