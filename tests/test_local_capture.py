from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import typer

from ai_ops.materials.capture import _private_output, _replay_file, _save_replay


def test_output_is_outside_worktree(tmp_path):
    repository = tmp_path / "checkout"
    repository.mkdir()
    (repository / ".git").touch()  # Linked worktrees have a .git file.
    with pytest.raises(typer.BadParameter):
        _private_output(repository / "nested" / "output")
    assert _private_output(tmp_path / "renders") == (tmp_path / "renders").resolve()


def test_wsl_replay_mapping(tmp_path):
    host = r"C:\Media\Replays"
    assert _replay_file(host + r"\demo.mkv", host, tmp_path) == tmp_path / "demo.mkv"
    with pytest.raises(ValueError):
        _replay_file(r"D:\Other\demo.mkv", host, tmp_path)
    assert _replay_file("clip.mkv", None, None) == Path("clip.mkv")


def test_replay_uses_new_save_and_checks_scene():
    client = Mock()
    client.get_current_program_scene.return_value.current_program_scene_name = "demo"
    client.get_replay_buffer_status.return_value.output_active = True
    client.get_last_replay_buffer_replay.side_effect = [
        SimpleNamespace(saved_replay_path=name) for name in ("old.mkv", "new.mkv")
    ]
    with pytest.raises(ValueError):
        _save_replay(client, "another")
    client.save_replay_buffer.assert_not_called()
    assert _save_replay(client, "demo") == "new.mkv"
    client.save_replay_buffer.assert_called_once_with()


def test_replay_unknown_is_not_retried():
    client = Mock()
    client.get_current_program_scene.return_value.current_program_scene_name = "demo"
    client.get_replay_buffer_status.return_value.output_active = True
    with pytest.raises(TimeoutError):
        _save_replay(client, "demo", timeout=0)
    client.save_replay_buffer.assert_called_once_with()
