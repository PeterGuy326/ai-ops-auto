"""Exercise the local Docker recipe without a daemon, credentials or network access."""

import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts" / "orca-vm"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="Linux/WSL Docker recipe")


@pytest.fixture
def lifecycle(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("lifecycle", SCRIPTS / "lifecycle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ORCA_VM_INSTANCE_ID", raising=False)
    return module


def test_recipe_uses_executable_commands_and_limits_the_host_environment():
    config = yaml.safe_load((ROOT / "orca.yaml").read_text())
    recipe = next(item for item in config["environmentRecipes"] if item["id"] == "ai-ops")
    assert "checkoutMode" not in recipe
    assert "SSH_AUTH_SOCK" in recipe["passEnv"]
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "*"} & set(recipe["passEnv"])
    assert os.access(ROOT / config["scripts"]["setup"], os.X_OK)
    for action in ("create", "suspend", "resume", "destroy"):
        executable, verb = shlex.split(recipe[action])
        assert os.access(ROOT / executable, os.X_OK)
        assert verb == action


def test_setup_is_worktree_local_and_fails_fast(tmp_path):
    scripts = tmp_path / "scripts" / "orca-vm"
    scripts.mkdir(parents=True)
    setup = scripts / "setup.sh"
    shutil.copy(SCRIPTS / "setup.sh", setup)
    commands = tmp_path / ".venv" / "bin"
    commands.mkdir(parents=True)
    for name in ("uv", "npm", "ai-ops"):
        program = commands / name
        program.write_text(
            "#!/bin/bash\nset -eu\n"
            'test "$PWD/.venv" = "$UV_PROJECT_ENVIRONMENT"\n'
            'test -z "${GH_TOKEN-}${GITHUB_TOKEN-}${GIT_ASKPASS-}"\n'
            'echo "${0##*/} $*" >> calls\n'
            "if [[ ${0##*/} = ai-ops ]]; then\n"
            '  test "$DATABASE_URL" = sqlite:///./data/ai_ops.db\n'
            '  test "$AUTO_PUBLISH_ENABLED" = false\n'
            "fi\n"
            'if [[ ${0##*/} = uv ]]; then exit "$UV_EXIT"; fi\n'
        )
        program.chmod(0o755)
    env = dict(
        PATH=f"{commands}:{os.defpath}",
        UV_EXIT="0",
        GH_TOKEN="test-only",
        GIT_ASKPASS="unused",
        DATABASE_URL="unused",
        AUTO_PUBLISH_ENABLED="true",
    )
    subprocess.run([setup], env=env, check=True)
    calls = tmp_path / "calls"
    assert calls.read_text().splitlines() == [
        "uv sync --locked --extra dev --extra feishu --extra jobhunt",
        "npm --prefix frontend ci --no-audit --no-fund",
        "npm --prefix frontend run build",
        "ai-ops init-db",
    ]
    assert not (tmp_path / ".env").exists()
    calls.unlink()
    assert subprocess.run([setup], env={**env, "UV_EXIT": "7"}).returncode == 7
    assert len(calls.read_text().splitlines()) == 1


def test_port_reuse_and_late_destroy_preserve_other_pins(lifecycle, tmp_path):
    if not shutil.which("ssh-keygen"):
        pytest.skip("OpenSSH is not installed")
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    known = ssh / "known_hosts"
    other = "[127.0.0.1]:1234 ssh-ed25519 unrelated"
    known.write_text(other + "\n")
    lifecycle.host_pin("first", 2222, "ssh-ed25519 key-one")
    lifecycle.host_pin("second", 2222, "ssh-ed25519 key-two")
    lifecycle.host_pin("first", 2222, "ssh-ed25519 key-one", remove=True)
    assert known.read_text().splitlines() == [
        other,
        "[127.0.0.1]:2222 ssh-ed25519 key-two orca-second",
    ]
    lifecycle.host_pin("second", 2222, "ssh-ed25519 key-two", remove=True)
    assert known.read_text() == other + "\n"


def test_orphan_cleanup_scoped_to_instance(lifecycle, monkeypatch, tmp_path):
    calls = Mock(side_effect=["a" * 64, ""])
    monkeypatch.setattr(lifecycle, "output", calls)
    monkeypatch.setattr(lifecycle.sys, "stdin", io.StringIO('{"instanceId":"orphan"}'))
    journal = tmp_path / "orca-ai-ops-orphan.json"
    journal.write_text(json.dumps({"resourceId": "a" * 64, "port": 2222, "key": "ssh-ed25519 pin"}))
    lifecycle.host_pin("a" * 64, 2222, "ssh-ed25519 pin")
    assert lifecycle.main("destroy", "unused", "unused", tmp_path) == {}
    assert not journal.exists()
    assert not (tmp_path / ".ssh" / "known_hosts").read_text()
    lookup, destroy = calls.call_args_list
    assert "name=^/orca-ai-ops-orphan$" in lookup.args
    assert f"label={lifecycle.LABEL}=orphan" in lookup.args
    assert destroy.args == ("docker", "rm", "--force", "a" * 64)


def test_stale_payload_cannot_delete_replacement(lifecycle, monkeypatch, tmp_path):
    monkeypatch.setattr(lifecycle, "find_container", lambda _: "replacement")
    payload = {"instanceId": "one", "recipeResult": {"userData": {"resourceId": "stale"}}}
    monkeypatch.setattr(lifecycle.sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(lifecycle, "output", Mock(side_effect=AssertionError("unexpected command")))
    with pytest.raises(RuntimeError, match="no longer matches"):
        lifecycle.main("destroy", "unused", "unused", tmp_path)


def test_names_are_bounded_and_distinct_after_sanitizing(lifecycle):
    prefix = "z" * 200
    names = {lifecycle.container_name(i) for i in (prefix + "a", prefix + "b", "a:b", "a-b")}
    assert len(names) == 4
    assert all(len(name) < 80 and ":" not in name for name in names)
    with pytest.raises(ValueError, match="instance ID"):
        lifecycle.container_name("")


def test_failed_create_rolls_back_container_and_pin(lifecycle, monkeypatch, tmp_path):
    monkeypatch.setenv("ORCA_VM_INSTANCE_ID", "attempt")
    monkeypatch.setattr(lifecycle, "find_container", lambda _: "")
    monkeypatch.setattr(lifecycle, "identity", lambda: ("local-key", "ssh-ed25519 public-key"))
    monkeypatch.setattr(lifecycle, "output", Mock(side_effect=["new-container", "started"]))
    monkeypatch.setattr(lifecycle, "target_key", lambda _: (2222, "ssh-ed25519 host-key"))
    monkeypatch.setattr(lifecycle, "connect", Mock(side_effect=RuntimeError("SSH failed")))
    run = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(lifecycle.sp, "run", run)
    with pytest.raises(RuntimeError, match="SSH failed"):
        lifecycle.main("create", "image", "volume", tmp_path)
    create = lifecycle.output.call_args_list[0].args
    assert "--init" in create
    assert "127.0.0.1::22" in create
    assert "type=volume,src=volume,dst=/var/lib/orca-codex,readonly" in create
    assert "ORCA_SSH_PUBLIC_KEY=ssh-ed25519 public-key" in create
    assert run.call_args.args[0] == ["docker", "rm", "--force", "new-container"]
    assert not (tmp_path / "orca-ai-ops-attempt.json").exists()
    assert not (tmp_path / ".ssh" / "known_hosts").read_text()


def test_resume_does_not_replace_a_missing_checkout(lifecycle, monkeypatch, tmp_path):
    monkeypatch.setattr(lifecycle, "find_container", lambda _: "")
    monkeypatch.setattr(lifecycle, "identity", lambda: ("local-key", "ssh-ed25519 public-key"))
    monkeypatch.setattr(lifecycle.sys, "stdin", io.StringIO('{"instanceId":"missing"}'))
    with pytest.raises(RuntimeError, match="Cannot resume"):
        lifecycle.main("resume", "image", "volume", tmp_path)


@pytest.mark.parametrize("message", ["Connection refused", "Connection reset by peer"])
def test_ssh_retries_only_startup_errors(lifecycle, monkeypatch, message):
    run = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 255, stderr=message),
            subprocess.CompletedProcess([], 0),
        ]
    )
    monkeypatch.setattr(lifecycle.sp, "run", run)
    monkeypatch.setattr(lifecycle.time, "sleep", lambda _: None)
    lifecycle.connect("container", "key", 2222)
    assert run.call_count == 2
    assert "StrictHostKeyChecking=yes" in run.call_args.args[0]
    run.reset_mock(side_effect=True)
    run.return_value = subprocess.CompletedProcess([], 255, stderr="Host key verification failed")
    with pytest.raises(RuntimeError, match="Host key verification failed"):
        lifecycle.connect("container", "key", 2222)
    assert run.call_count == 1


@pytest.mark.parametrize("exit_code", [0, 1])
def test_doctor_askpass_is_scoped_and_disappears_on_exit(tmp_path, exit_code):
    cli = tmp_path / ".orca" / "cli" / "bin" / "orca"
    cli.parent.mkdir(parents=True)
    cli.write_text(
        """#!/bin/bash
set -eu
test "$*" = "vm env doctor --run-setup --json"
test "$GIT_TERMINAL_PROMPT" = 0
test "$GIT_CONFIG_KEY_0" = credential.helper
test -z "$GIT_CONFIG_VALUE_0"
if grep -Fq "$GH_TOKEN" "$GIT_ASKPASS"; then exit 10; fi
test "$("$GIT_ASKPASS" "Username for 'https://github.com': ")" = x-access-token
test "$("$GIT_ASKPASS" "Password for 'https://x-access-token@github.com': ")" = "$GH_TOKEN"
if "$GIT_ASKPASS" "Password for 'https://x-access-token@example.invalid': "; then exit 11; fi
echo "$GIT_ASKPASS"
exit "$DOCTOR_EXIT"
"""
    )
    cli.chmod(0o755)
    completed = subprocess.run(
        [SCRIPTS / "doctor.sh"],
        env=dict(
            HOME=str(tmp_path),
            TMPDIR=str(tmp_path),
            PATH=os.defpath,
            GH_TOKEN="placeholder-for-unit-test",
            DOCTOR_EXIT=str(exit_code),
        ),
        text=True,
        capture_output=True,
    )
    assert completed.returncode == exit_code
    helper = Path(completed.stdout.strip())
    assert helper.parent == tmp_path
    assert not helper.exists()


def test_codex_sign_out_warns_but_other_errors_stop_startup(lifecycle, monkeypatch, capsys):
    status = Mock(
        side_effect=[
            subprocess.CompletedProcess([], 0, stdout="Logged in using ChatGPT"),
            subprocess.CompletedProcess([], 1, stdout="Not logged in\n"),
            subprocess.CompletedProcess([], 1, stdout="Cannot read credential store"),
            subprocess.CompletedProcess([], 127, stdout="Command not found"),
        ]
    )
    monkeypatch.setattr(lifecycle.sp, "run", status)
    runtime = ["docker", "exec", "test-container"]
    lifecycle.check_codex(runtime)
    assert capsys.readouterr().err == ""
    lifecycle.check_codex(runtime)
    captured = capsys.readouterr()
    assert not captured.out
    assert "Warning: Codex is not signed in" in captured.err
    for _ in range(2):
        with pytest.raises(RuntimeError, match="codex login status failed"):
            lifecycle.check_codex(runtime)
