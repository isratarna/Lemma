"""Sandboxes that run LLM-written verification programs.

``get_sandbox()`` picks the implementation from ``VERIFIER_SANDBOX`` ("local" | "docker").
"""

from app.verifier.config import VerifierSettings, get_verifier_settings
from app.verifier.sandbox.base import Sandbox, SandboxError, SandboxResult
from app.verifier.sandbox.docker import DockerSandbox
from app.verifier.sandbox.local import LocalSubprocessSandbox

__all__ = [
    "DockerSandbox",
    "LocalSubprocessSandbox",
    "Sandbox",
    "SandboxError",
    "SandboxResult",
    "get_sandbox",
]


def get_sandbox(settings: VerifierSettings | None = None) -> Sandbox:
    s = settings or get_verifier_settings()
    if s.sandbox == "docker":
        return DockerSandbox(
            image=s.docker_image,
            docker=s.docker_binary,
            cpus=s.docker_cpus,
            pids_limit=s.docker_pids_limit,
            runtime=s.docker_runtime,
            max_output_bytes=s.max_output_bytes,
        )
    return LocalSubprocessSandbox(max_output_bytes=s.max_output_bytes)
