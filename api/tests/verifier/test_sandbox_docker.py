import json

import pytest

from app.verifier.config import VerifierSettings
from app.verifier.sandbox import DockerSandbox, LocalSubprocessSandbox, SandboxError, get_sandbox
from app.verifier.sandbox.docker import WORKDIR
from app.verifier.sandbox.local import BOOTSTRAP_PATH


def _flag_value(cmd: list[str], flag: str) -> str:
    return cmd[cmd.index(flag) + 1]


def test_command_has_the_isolation_flags():
    sb = DockerSandbox(image="marginalia-verifier:test", cpus=0.5, pids_limit=32, tmpfs_mb=16)
    cmd = sb.command(name="v-1", timeout_s=7.2, mem_mb=256)
    assert cmd[:4] == ["docker", "run", "--rm", "-i"]
    assert _flag_value(cmd, "--name") == "v-1"
    assert _flag_value(cmd, "--network") == "none"
    assert "--read-only" in cmd
    assert _flag_value(cmd, "--memory") == "256m"
    assert _flag_value(cmd, "--memory-swap") == "256m"  # no swap on top of the limit
    assert _flag_value(cmd, "--cpus") == "0.5"
    assert _flag_value(cmd, "--pids-limit") == "32"
    assert _flag_value(cmd, "--user") == "nobody"
    assert _flag_value(cmd, "--cap-drop") == "ALL"
    assert _flag_value(cmd, "--security-opt") == "no-new-privileges"
    assert _flag_value(cmd, "--tmpfs") == f"{WORKDIR}:rw,noexec,nosuid,nodev,size=16m"
    assert _flag_value(cmd, "--workdir") == WORKDIR
    ulimits = [cmd[i + 1] for i, x in enumerate(cmd) if x == "--ulimit"]
    assert "cpu=9:9" in ulimits
    assert "core=0:0" in ulimits
    assert "--runtime" not in cmd
    # No host env, volumes or ports are passed through.
    assert not {"-e", "--env", "--env-file", "-v", "--volume", "--mount", "-p"} & set(cmd)


def test_command_runs_the_bootstrap_with_python_isolated():
    cmd = DockerSandbox(image="img:1").command(name="n", timeout_s=10, mem_mb=512)
    i = cmd.index("img:1")
    assert cmd[i + 1 : i + 7] == ["python", "-I", "-B", "-X", "utf8", "-c"]
    assert cmd[i + 7] == BOOTSTRAP_PATH.read_text(encoding="utf-8")
    assert cmd[i + 8 :] == [WORKDIR, "512", "11"]


def test_optional_runtime():
    cmd = DockerSandbox(runtime="runsc").command(name="n", timeout_s=1, mem_mb=64)
    assert _flag_value(cmd, "--runtime") == "runsc"
    assert cmd.index("--runtime") < cmd.index(DockerSandbox().image)


def test_missing_docker_binary_raises():
    sb = DockerSandbox(docker="definitely-not-docker-xyz")
    with pytest.raises(SandboxError, match="not found"):
        sb.run("print(1)")
    assert DockerSandbox.available("definitely-not-docker-xyz") is False


def test_get_sandbox_selects_by_setting(monkeypatch):
    assert isinstance(get_sandbox(VerifierSettings(_env_file=None)), LocalSubprocessSandbox)
    docker = get_sandbox(
        VerifierSettings(_env_file=None, sandbox="docker", docker_image="x:2", docker_cpus=2)
    )
    assert isinstance(docker, DockerSandbox)
    assert docker.image == "x:2"
    assert docker.cpus == 2
    monkeypatch.setenv("VERIFIER_SANDBOX", "docker")
    assert isinstance(get_sandbox(VerifierSettings(_env_file=None)), DockerSandbox)


def test_invalid_sandbox_setting_is_rejected(monkeypatch):
    monkeypatch.setenv("VERIFIER_SANDBOX", "chroot")
    with pytest.raises(ValueError, match="sandbox"):
        VerifierSettings(_env_file=None)


@pytest.mark.skipif(not DockerSandbox.available(), reason="docker is not installed/running")
def test_real_docker_run():  # pragma: no cover - needs docker and the built image
    sb = DockerSandbox()
    res = sb.run("import json, numpy\nprint(json.dumps({'value': float(numpy.float64(0.25))}))")
    assert res.ok, res.stderr
    assert json.loads(res.stdout.strip()) == {"value": 0.25}
    net = sb.run("import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=2)")
    assert net.exit_code != 0
    ro = sb.run("open('/etc/passwd', 'a').write('x')")
    assert ro.exit_code != 0
    slow = sb.run("while True: pass", timeout_s=2)
    assert slow.timed_out
