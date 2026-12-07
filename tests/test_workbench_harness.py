import concurrent.futures
import json
import sys

import pytest
from typer.testing import CliRunner

from ai_ops.agent_contract import harness
from ai_ops.config import settings


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    runner = CliRunner()
    def command(*args):
        result = runner.invoke(harness.app, [str(a) for a in args])
        assert result.exit_code == 0, (result.stdout, result.exception)
        return json.loads(result.stdout) if result.stdout else None

    recipe = [{"name": name, "role": "producer", "capability": "produce", "channel": name,
               "account": "example", "acceptance": "check receipt"} for name in ("a", "b")]
    def write(name, value):
        p = tmp_path / name
        p.write_text(json.dumps(value), encoding="utf-8")
        return p
    command("edit", "sop", 0, write("sop.json", {"steps": recipe}))
    command("edit", "draft", 0, write("draft.json", {"body": "one"}))
    command("plan", "r", "exercise", "fixture", "sop", 1, "draft")
    binding = {"role": "producer", "capability": "produce", "account": "example",
               "bot": "synthetic", "channel": "b", "max_budget": 0, "external_effect": False,
               "command": [sys.executable, "-c", "print('{\"receipt\":\"ok\"}')"]}
    return command, write, binding


def test_scoped_resume_and_versions(sample):
    command, write, binding = sample
    path = write("deployment.json", {"bindings": [binding]})
    command("pause", "r")
    assert not command("work", "r", path)["claimed"]
    command("edit", "draft", 1, write("revision.json", {"body": "second"}))
    command("resume", "r")
    assert command("work", "r", path)["state"] == "done"
    run = command("read", "r")
    a, b = run["steps"]
    assert a["state"] == "blocked" and b["state"] == "done" and b["revision"] == 2
    assert command("document", "draft", "--version", 1)["content"]["body"] == "one"
    assert not command("work", "r", path)["claimed"]
    assert run == command("read", "r")
    with pytest.raises(Exception, match="Revision conflict"):
        harness.edit("draft", 1, path)


def test_fenced_claim_expiry_and_reconciliation(sample, monkeypatch):
    command, _, binding = sample
    deployment = harness.Deployment(bindings=[{**binding, "external_effect": True}])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: harness.acquire("r", deployment), range(2)))
    claim, = [c for c in claims if c]
    _, token, payload = claim
    assert payload["document"] == "draft"
    clock = harness.time.time() + 86401
    monkeypatch.setattr(harness.time, "time", lambda: clock)
    assert harness.acquire("r", deployment) is None
    with pytest.raises(Exception, match="Lease no longer"):
        harness.finish("r", "b", token, "done", {})
    assert command("read", "r")["steps"][1]["state"] == "unknown"
    command("reconcile", "r", "b", "independent receipt", "--delivered")
    row = command("read", "r")
    assert row["steps"][1]["result"]["receipt"] == "independent receipt"
    assert row["events"][-1]["at"] - row["events"][0]["at"] >= 86400


def test_reject_dependency_cycles_and_deferred_schedule(sample):
    command, write, binding = sample
    with pytest.raises(ValueError):
        harness.SOP(steps=[{"name": "a", "dependencies": ["a"], "role": "r", "channel": "c",
                            "account": "a", "capability": "x", "acceptance": "ok"}])
    command("edit", "draft", 1, write("later.json", {"not_before": "2099-01-01T00:00:00Z"}))
    assert not command("work", "r", write("bindings.json", {"bindings": [binding]}))["claimed"]


def test_trim_preserves_audio_and_indexes_timecodes(tmp_path):
    import shutil
    import subprocess
    from ai_ops.agent_contract.media_worker import Preset, capture

    if not shutil.which("ffmpeg"):
        pytest.skip("requires ffmpeg")
    source = tmp_path / "synthetic.mkv"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=blue:s=128x128:r=25", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "3", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)], check=True)
    result = capture(Preset(kind="trim", output=tmp_path / "output", source=source,
                            start_seconds=1, seconds=1))
    assert set(result["tracks"]) == {"Audio", "Video"} and result["decoded"]
    assert result["end_seconds"] == pytest.approx(2, abs=0.1)
    assert len(result["receipt"]) == 64
