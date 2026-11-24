"""LibreOffice headless converter: ``soffice --headless --convert-to pdf``.

Each conversion gets a fresh LibreOffice user profile in a temp dir (``-env:UserInstallation``),
so conversions can run in parallel and never share or corrupt a profile, and HOME points
there too. The child gets an allowlisted environment (no API keys), a wall-clock timeout,
and on timeout its whole process group is killed (soffice starts a ``soffice.bin`` child).

Security: LibreOffice parses untrusted files. In production it runs inside the worker
container as a non-root user. PPTX files can't carry macros (that's .pptm, which the
upload route rejects) and LibreOffice doesn't run macros headless by default.
"""

import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from app.config import Settings
from app.convert.base import UNAVAILABLE_MESSAGE, ConversionError, ConversionUnavailable

log = logging.getLogger(__name__)

_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TZ",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "WINDIR",
    "FONTCONFIG_PATH",
    "FONTCONFIG_FILE",
)
STDERR_TAIL = 500


class SofficeConverter:
    name = "soffice"

    def __init__(self, binary: str = "soffice") -> None:
        self.binary = binary

    @classmethod
    def from_settings(cls, settings: Settings) -> "SofficeConverter":
        return cls(settings.soffice_binary)

    def executable(self) -> str | None:
        found = shutil.which(self.binary)
        if found is not None or self.binary not in ("soffice", "libreoffice"):
            return found
        # The Windows and macOS installers don't put soffice on PATH: look where they put it.
        for candidate in _default_locations():
            if candidate.is_file():
                return str(candidate)
        return None

    def convert_to_pdf(self, source: Path, out_dir: Path, *, timeout: float) -> Path:
        exe = self.executable()
        if exe is None:
            raise ConversionUnavailable(f"{UNAVAILABLE_MESSAGE} (LibreOffice is not installed)")
        out_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="soffice-profile-") as profile:
            env = {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}
            env["HOME"] = profile
            cmd = [
                exe,
                f"-env:UserInstallation={Path(profile).as_uri()}",
                "--headless",
                "--invisible",
                "--nologo",
                "--nodefault",
                "--nolockcheck",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                str(out_dir),
                str(source),
            ]
            returncode, stderr = _run(cmd, env=env, cwd=profile, timeout=timeout)
        out = out_dir / f"{source.stem}.pdf"
        if returncode != 0 or not out.is_file() or out.stat().st_size == 0:
            tail = stderr.strip()[-STDERR_TAIL:]
            raise ConversionError(
                f"LibreOffice could not convert the file (exit code {returncode})"
                + (f": {tail}" if tail else "")
            )
        return out


def _default_locations() -> list[Path]:
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
        roots += [r"C:\Program Files", r"C:\Program Files (x86)"]
        return [Path(r) / "LibreOffice" / "program" / "soffice.exe" for r in roots if r]
    if sys.platform == "darwin":
        return [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]
    return []


def _run(cmd: list[str], *, env: dict[str, str], cwd: str, timeout: float) -> tuple[int, str]:
    posix = sys.platform != "win32"
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, resolved executable, no shell
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=cwd,
        start_new_session=posix,
    )
    try:
        _, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_tree(proc, posix=posix)
        proc.communicate()
        raise ConversionError(f"LibreOffice timed out after {timeout:.0f} s") from exc
    return proc.returncode, err.decode("utf-8", "replace")


def _kill_tree(proc: subprocess.Popen[bytes], *, posix: bool) -> None:
    try:
        if posix:
            os.killpg(proc.pid, signal.SIGKILL)
        else:  # pragma: no cover - Windows
            subprocess.run(  # noqa: S603
                [shutil.which("taskkill") or "taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
            )
    except (ProcessLookupError, PermissionError, OSError):
        pass
    proc.kill()
