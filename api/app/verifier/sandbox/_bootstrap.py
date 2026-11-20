"""Child-side bootstrap for the verifier sandboxes (stdlib only, no ``app`` imports).

Run as ``python -I -B -X utf8 _bootstrap.py <workdir> <mem_mb> <cpu_s>`` (local sandbox) or
via ``python -I -B -X utf8 -c <this source> ...`` (Docker sandbox). The program to execute is
read from stdin as UTF-8, compiled under the file name ``solution.py`` and run as
``__main__``.

Before the program starts, this script:

* pins BLAS/OpenMP thread pools to one thread (the parent passes an empty environment),
* on POSIX, sets ``RLIMIT_AS`` / ``RLIMIT_CPU`` / ``RLIMIT_NPROC`` / ``RLIMIT_FSIZE`` /
  ``RLIMIT_CORE`` (the ``resource`` module does not exist on Windows, so there are no
  memory or CPU limits there, only the parent's wall-clock timeout and output cap),
* pre-imports ``ctypes`` (its own import loads kernel32/libpython) and then installs a
  ``sys.addaudithook`` hook that raises ``PermissionError`` for network access, process
  creation and signalling, writes outside the work dir, reads outside the interpreter's own
  install tree / the work dir, raw ``ctypes`` library and memory access, and ``gc``
  introspection that could be used to find and patch the hook.

THIS IS BEST-EFFORT HARDENING, NOT A SECURITY BOUNDARY. Audit hooks run inside the same
interpreter as the untrusted code; a determined program can defeat them (e.g. by
monkeypatching the stdlib modules the hook relies on, via native extension modules that do
I/O without raising audit events, or via ``_posixsubprocess.fork_exec`` on POSIX, which the
NPROC limit is what stops). The real boundary in production is the Docker sandbox.
"""

import os
import sys

BLOCKED_PREFIX = "blocked by verifier sandbox"

_THREAD_VARS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)

# Events that are refused outright.
_DENY_EVENTS = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.spawn",
        "os.posix_spawn",
        "os.fork",
        "os.forkpty",
        "os.startfile",
        "os.startfile/2",
        "os.kill",
        "os.killpg",
        "signal.pthread_kill",
        "pty.spawn",
        "_winapi.CreateProcess",
        "_winapi.OpenProcess",
        "_winapi.TerminateProcess",
        "ctypes.dlopen",
        "ctypes.dlsym",
        "ctypes.dlsym/handle",
        "ctypes.cdata",
        "ctypes.cdata/buffer",
        "ctypes.string_at",
        "ctypes.wstring_at",
        "ctypes.PyObj_FromPtr",
        "ctypes.set_exception",
        "gc.get_objects",
        "gc.get_referrers",
        "gc.get_referents",
        "sys.remote_exec",
        "sys.monitoring.register_callback",
        "webbrowser.open",
        "winreg.ConnectRegistry",
        "winreg.CreateKey",
        "winreg.DeleteKey",
        "winreg.DeleteValue",
        "winreg.LoadKey",
        "winreg.SaveKey",
        "winreg.SetValue",
        "winreg.DisableReflectionKey",
        "winreg.EnableReflectionKey",
    }
)
_DENY_PREFIXES = ("socket.", "urllib.", "http.", "ftplib.", "smtplib.", "imaplib.", "poplib.")

# event -> indices of the path arguments that must stay inside the work dir.
_WRITE_PATH_EVENTS = {
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.link": (0, 1),
    "os.symlink": (0, 1),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.chflags": (0,),
    "os.lchflags": (0,),
    "os.lchmod": (0,),
    "os.truncate": (0,),
    "os.utime": (0,),
    "os.mkfifo": (0,),
    "os.mknod": (0,),
    "os.setxattr": (0,),
    "os.removexattr": (0,),
    "shutil.copyfile": (1,),
    "shutil.copymode": (1,),
    "shutil.copystat": (1,),
    "shutil.copytree": (1,),
    "shutil.chown": (0,),
    "shutil.make_archive": (0,),
    "shutil.move": (0, 1),
    "shutil.rmtree": (0,),
    "shutil.unpack_archive": (1,),
}
_READ_PATH_EVENTS = {"os.listdir": (0,), "os.scandir": (0,), "glob.glob": (0,)}

_WRITE_FLAGS = (
    os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC | getattr(os, "O_EXCL", 0)
)

# Extra read-only locations libraries legitimately probe on Linux.
_POSIX_READ_ROOTS = (
    "/dev/null",
    "/dev/urandom",
    "/dev/random",
    "/proc/self/",
    "/proc/cpuinfo",
    "/proc/meminfo",
    "/sys/devices/system/cpu/",
    "/sys/fs/cgroup/",
    "/etc/localtime",
    "/usr/share/zoneinfo/",
)


def _set_rlimits(mem_mb: int, cpu_s: int) -> None:
    try:
        import resource  # noqa: PLC0415 - POSIX only
    except ImportError:  # Windows: no rlimits; the parent's wall-clock timeout still applies.
        return
    mem = mem_mb * 1024 * 1024
    for name, value in (
        ("RLIMIT_AS", mem),
        ("RLIMIT_CPU", cpu_s),
        ("RLIMIT_NPROC", 0),
        ("RLIMIT_FSIZE", 16 * 1024 * 1024),
        ("RLIMIT_CORE", 0),
    ):
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:  # noqa: SIM105 - keep the bootstrap free of extra imports
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            # e.g. a hard limit already lower than ours: keep the stricter one.
            pass


def _make_hook(workdir: str):  # noqa: PLR0915
    norm = os.path.normcase
    realpath = os.path.realpath
    fspath = os.fspath
    fsdecode = os.fsdecode
    sep = os.sep

    def _root(p: str) -> str:
        p = norm(realpath(p))
        return p if p.endswith(sep) else p + sep

    work_root = _root(workdir)
    read_roots = {work_root}
    for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix, *sys.path):
        if p:
            read_roots.add(_root(p))
    read_files = {norm(realpath(os.devnull))}
    if os.name == "posix":
        for p in _POSIX_READ_ROOTS:
            (read_roots if p.endswith("/") else read_files).add(p)
        read_roots.add(f"/proc/{os.getpid()}/")
    read_roots_t = tuple(sorted(read_roots))
    read_files_f = frozenset(read_files)

    try:
        import ctypes  # noqa: PLC0415

        allowed_cfuncs = frozenset({ctypes._cast_addr})
    except ImportError:  # pragma: no cover - ctypes missing in a stripped build
        allowed_cfuncs = frozenset()

    state = {"busy": False}

    def _resolve(path):
        if path is None or isinstance(path, int):
            return None  # an already-open fd, or "current dir" for listdir
        try:
            p = fsdecode(fspath(path))
        except TypeError:
            return None
        return norm(realpath(p))

    def _inside(p: str, roots) -> bool:
        q = p if p.endswith(sep) else p + sep
        return any(q.startswith(r) for r in roots)

    def _deny(event: str, detail: str = "") -> None:
        msg = f"{BLOCKED_PREFIX}: {event}"
        if detail:
            msg += f" ({detail})"
        raise PermissionError(msg)

    def hook(event: str, args: tuple) -> None:  # noqa: PLR0912
        if state["busy"]:
            return
        if event in _DENY_EVENTS or event.startswith(_DENY_PREFIXES):
            _deny(event)
        if event == "ctypes.call_function":
            if args and args[0] in allowed_cfuncs:
                return
            _deny(event)
        if event == "object.__setattr__" and args and args[0] is hook:
            _deny(event)
        if event == "open":
            path, mode, flags = (*args, None, None, None)[:3]
            writing = bool(mode and any(c in str(mode) for c in "wax+")) or bool(
                isinstance(flags, int) and flags & _WRITE_FLAGS
            )
            state["busy"] = True
            try:
                p = _resolve(path)
                if p is None:
                    return
                if writing:
                    if not _inside(p, (work_root,)):
                        _deny("write outside the work dir", p)
                elif p not in read_files_f and not _inside(p, read_roots_t):
                    _deny("read outside allowed roots", p)
            finally:
                state["busy"] = False
            return
        idx = _WRITE_PATH_EVENTS.get(event)
        roots = (work_root,)
        if idx is None:
            idx = _READ_PATH_EVENTS.get(event)
            roots = read_roots_t
        if idx is None:
            return
        state["busy"] = True
        try:
            for i in idx:
                if i < len(args):
                    p = _resolve(args[i])
                    if p is not None and p not in read_files_f and not _inside(p, roots):
                        _deny(event, p)
        finally:
            state["busy"] = False

    return hook


def main() -> int:
    workdir = os.path.realpath(sys.argv[1])
    mem_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 512
    cpu_s = int(sys.argv[3]) if len(sys.argv) > 3 else 10

    os.chdir(workdir)
    for var in _THREAD_VARS:
        os.environ[var] = "1"
    os.environ["HOME"] = workdir
    os.environ["MPLCONFIGDIR"] = workdir

    code = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115 - lives for the process

    import linecache  # noqa: PLC0415
    import traceback  # noqa: PLC0415

    linecache.cache["solution.py"] = (len(code), None, code.splitlines(True), "solution.py")
    try:
        compiled = compile(code, "solution.py", "exec")
    except SyntaxError:
        traceback.print_exc(limit=0)
        return 1

    _set_rlimits(mem_mb, cpu_s)
    hook = _make_hook(workdir)
    sys.argv = ["solution.py"]
    sys.addaudithook(hook)

    namespace = {"__name__": "__main__", "__file__": "solution.py", "__builtins__": __builtins__}
    try:
        exec(compiled, namespace)  # noqa: S102 - this is the sandboxed program
    except SystemExit as exc:
        code_ = exc.code
        if code_ is None:
            return 0
        if isinstance(code_, int):
            return code_
        print(code_, file=sys.stderr)
        return 1
    except BaseException as exc:
        tb = exc.__traceback__
        # Drop this bootstrap frame so the trace starts in solution.py.
        traceback.print_exception(type(exc), exc, tb.tb_next if tb is not None else None)
        return 1
    finally:
        try:  # noqa: SIM105
            sys.stdout.flush()
        except Exception:  # noqa: S110
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
