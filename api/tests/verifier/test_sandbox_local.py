import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from app.verifier.sandbox.local import LocalSubprocessSandbox

BLOCKED = "blocked by verifier sandbox"


def test_happy_path_prints_json(sandbox):
    res = sandbox.run("import json\nprint(json.dumps({'value': 1/4, 'unit': None}))")
    assert res.ok
    assert res.exit_code == 0
    assert not res.timed_out
    assert json.loads(res.stdout.strip()) == {"value": 0.25, "unit": None}
    assert res.duration_ms > 0


def test_scientific_stack_is_importable(sandbox):
    code = """
import json
import numpy as np, sympy as sp, scipy.stats, scipy.integrate, scipy.optimize
x = sp.symbols('x')
exact = 1 - sp.Rational(5, 6) ** 4
area = scipy.integrate.quad(lambda t: t * t, 0, 1)[0]
root = scipy.optimize.brentq(lambda t: t**2 - 2, 0, 2)
print(json.dumps({"value": float(exact), "exact": str(exact), "area": area, "root": root,
                  "cdf": float(scipy.stats.norm.cdf(0)), "det": float(np.linalg.det(np.eye(3))),
                  "int": str(sp.integrate(sp.exp(-x**2), (x, -sp.oo, sp.oo)))}))
"""
    res = sandbox.run(code, timeout_s=60)
    assert res.ok, res.stderr
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["exact"] == "671/1296"
    assert out["area"] == pytest.approx(1 / 3)
    assert out["root"] == pytest.approx(2**0.5)
    assert out["cdf"] == 0.5
    assert out["int"] == "sqrt(pi)"


def test_uncaught_exception_gives_traceback_and_nonzero_exit(sandbox):
    res = sandbox.run("x = 1\nraise ValueError('boom')\n")
    assert res.exit_code == 1
    assert not res.ok
    assert "ValueError: boom" in res.stderr
    assert 'File "solution.py", line 2' in res.stderr
    assert "raise ValueError('boom')" in res.stderr  # source line shown via linecache


def test_syntax_error(sandbox):
    res = sandbox.run("def f(:\n  pass\n")
    assert res.exit_code == 1
    assert "SyntaxError" in res.stderr


def test_sys_exit_code_is_propagated(sandbox):
    assert sandbox.run("import sys; sys.exit(3)").exit_code == 3
    assert sandbox.run("import sys; sys.exit(0)").exit_code == 0


def test_timeout(sandbox):
    res = sandbox.run("while True:\n    pass\n", timeout_s=1.5)
    assert res.timed_out
    assert not res.ok
    assert res.duration_ms < 8000


def test_sleep_timeout(sandbox):
    res = sandbox.run("import time; print('started', flush=True); time.sleep(30)", timeout_s=1.5)
    assert res.timed_out
    assert "started" in res.stdout


def test_output_cap():
    sb = LocalSubprocessSandbox(max_output_bytes=4096)
    res = sb.run("while True:\n    print('x' * 100)\n", timeout_s=20)
    assert res.output_truncated
    assert not res.timed_out
    assert len(res.stdout.encode()) <= 4096
    assert not res.ok


def test_stderr_is_capped_too():
    sb = LocalSubprocessSandbox(max_output_bytes=2048)
    res = sb.run("import sys\nwhile True:\n    sys.stderr.write('e' * 100)\n", timeout_s=20)
    assert res.output_truncated
    assert len(res.stderr.encode()) <= 2048


def test_environment_is_empty_of_secrets(sandbox, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-secret")
    res = sandbox.run("import os, json; print(json.dumps(dict(os.environ)))")
    assert res.ok, res.stderr
    env = json.loads(res.stdout)
    assert "ANTHROPIC_API_KEY" not in env
    assert "sk-test-secret" not in res.stdout
    assert set(env) <= {
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "HOME",
        "MPLCONFIGDIR",
    }


def test_runs_in_a_temp_dir_that_is_deleted(sandbox):
    res = sandbox.run(
        "import os\nopen('scratch.txt', 'w').write('hi')\nos.mkdir('sub')\n"
        "open(os.path.join('sub', 'a.txt'), 'w').write('x')\nprint(os.getcwd())\n"
    )
    assert res.ok, res.stderr
    workdir = Path(res.stdout.strip())
    assert workdir.name.startswith("marginalia-verifier-")
    assert not workdir.exists()


def test_isolated_mode_ignores_cwd_modules(sandbox):
    # A module planted in the work dir must not shadow the real one.
    res = sandbox.run(
        "open('json.py', 'w').write('raise SystemExit(99)')\nimport json\nprint('real json')\n"
    )
    assert res.ok, res.stderr
    assert "real json" in res.stdout


@pytest.mark.parametrize(
    "code",
    [
        "import socket\nsocket.socket()",
        "import socket\nsocket.create_connection(('127.0.0.1', 9))",
        "import socket\nsocket.getaddrinfo('example.com', 80)",
        "import http.client\nhttp.client.HTTPConnection('127.0.0.1', 9).request('GET', '/')",
    ],
)
def test_network_is_blocked(sandbox, code):
    res = sandbox.run(code)
    assert res.exit_code != 0
    assert BLOCKED in res.stderr


def test_urlopen_fails(sandbox):
    # Default urlopen may already fail creating its SSL context in the empty environment;
    # either way no request leaves the sandbox.
    res = sandbox.run("import urllib.request\nurllib.request.urlopen('http://127.0.0.1:9')")
    assert res.exit_code != 0
    assert BLOCKED in res.stderr or "SSLError" in res.stderr


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess\nsubprocess.run([__import__('sys').executable, '-c', 'print(1)'])",
        "import os\nos.system('echo hi')",
        "import os, sys\nos.execv(sys.executable, [sys.executable, '-c', 'print(1)'])",
        "import os, sys\nos.spawnv(os.P_WAIT, sys.executable, [sys.executable, '-c', '1'])",
        "import multiprocessing\np = multiprocessing.Process(target=print)\np.start()\np.join()",
        "import os, signal\nos.kill(os.getppid(), signal.SIGTERM)",
    ],
)
def test_process_creation_is_blocked(sandbox, code):
    res = sandbox.run(code)
    assert res.exit_code != 0
    assert BLOCKED in res.stderr or "PermissionError" in res.stderr


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess\nprint(subprocess.check_output('echo hi', shell=True))",
        "import os\nprint(os.popen('echo hi').read())",
    ],
)
def test_shell_commands_fail(sandbox, code):
    # On Windows these already fail because the empty environment has no %ComSpec%;
    # on POSIX the audit hook blocks subprocess.Popen. Either way nothing runs.
    res = sandbox.run(code)
    assert res.exit_code != 0
    assert "hi" not in res.stdout
    assert BLOCKED in res.stderr or "shell not found" in res.stderr


def test_file_writes_outside_workdir_are_blocked(sandbox, tmp_path):
    target = tmp_path / "escaped.txt"
    for code in [
        f"open({str(target)!r}, 'w').write('x')",
        f"open({str(target)!r}, 'a').write('x')",
        f"import os\nos.open({str(target)!r}, os.O_WRONLY | os.O_CREAT)",
        f"import pathlib\npathlib.Path({str(target)!r}).write_text('x')",
        f"import os\nos.mkdir({str(tmp_path / 'newdir')!r})",
        "open('../escaped-relative.txt', 'w').write('x')",
        f"import numpy as np\nnp.save({str(tmp_path / 'arr.npy')!r}, np.zeros(3))",
    ]:
        res = sandbox.run(code, timeout_s=30)
        assert res.exit_code != 0, code
        assert BLOCKED in res.stderr, (code, res.stderr)
    assert not target.exists()
    assert not (tmp_path / "newdir").exists()
    assert not (tmp_path / "arr.npy").exists()


def test_deleting_or_renaming_outside_workdir_is_blocked(sandbox, tmp_path):
    victim = tmp_path / "keep.txt"
    victim.write_text("important")
    for code in [
        f"import os\nos.remove({str(victim)!r})",
        f"import os\nos.rename({str(victim)!r}, 'stolen.txt')",
        f"import shutil\nshutil.rmtree({str(tmp_path)!r})",
        f"import os\nos.chmod({str(victim)!r}, 0o777)",
    ]:
        res = sandbox.run(code)
        assert res.exit_code != 0, code
        assert BLOCKED in res.stderr, (code, res.stderr)
    assert victim.read_text() == "important"


def test_reading_files_outside_the_python_tree_is_blocked(sandbox):
    secret_dir = Path(tempfile.mkdtemp(prefix="verifier-secret-"))
    try:
        secret = secret_dir / ".env"
        secret.write_text("ANTHROPIC_API_KEY=sk-secret")
        res = sandbox.run(f"print(open({str(secret)!r}).read())")
        assert res.exit_code != 0
        assert BLOCKED in res.stderr
        assert "sk-secret" not in res.stdout
        res = sandbox.run(f"import os\nprint(os.listdir({str(secret_dir)!r}))")
        assert BLOCKED in res.stderr
    finally:
        secret.unlink()
        secret_dir.rmdir()


def test_reading_the_stdlib_is_allowed(sandbox):
    res = sandbox.run("import json, inspect\nprint(len(inspect.getsource(json)) > 0)")
    assert res.ok, res.stderr
    assert "True" in res.stdout


def test_ctypes_escape_hatches_are_blocked(sandbox):
    for code in [
        "import ctypes, ctypes.util\nctypes.CDLL(ctypes.util.find_library('c') or 'msvcrt')",
        "import ctypes\nctypes.string_at(id(1), 8)",
        "import ctypes\nctypes.memmove(0, 0, 0)",
        "import gc\ngc.get_objects()",
    ]:
        res = sandbox.run(code)
        assert res.exit_code != 0, code
        assert BLOCKED in res.stderr, (code, res.stderr)


@pytest.mark.skipif(sys.platform == "win32", reason="no rlimits on Windows (documented gap)")
def test_memory_limit_on_posix():
    sb = LocalSubprocessSandbox()
    res = sb.run("x = bytearray(2 * 1024 * 1024 * 1024)\nprint('allocated')", mem_mb=256)
    assert res.exit_code != 0
    assert "allocated" not in res.stdout
    assert "MemoryError" in res.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="no rlimits on Windows (documented gap)")
def test_fork_is_blocked_on_posix(sandbox):
    res = sandbox.run("import os\nos.fork()")
    assert res.exit_code != 0


def test_unicode_output_round_trips(sandbox):
    res = sandbox.run("print('≈ 0.518 µF π')")
    assert res.ok, res.stderr
    assert res.stdout.strip() == "≈ 0.518 µF π"


def test_parent_environment_untouched(sandbox):
    before = dict(os.environ)
    sandbox.run("import os\nos.environ['X'] = '1'")
    assert dict(os.environ) == before
