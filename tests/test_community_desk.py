import json
from types import SimpleNamespace

import httpx
from typer.testing import CliRunner

from ai_ops.news import community


def test_question_history_and_weekly_attribution(tmp_path, monkeypatch):
    monkeypatch.setattr(community.project_news.workflow, "settings", SimpleNamespace(data_dir=tmp_path))
    runner = CliRunner()

    def call(args):
        result = runner.invoke(community.app, ["--topic-id", "1", *args])
        assert result.exit_code == 0, (result.output, result.exception)
        return json.loads(result.stdout) if result.stdout else None

    stamp = community.now()
    call(["register", "forum", "https://example.org", "Only reply in person", "render",
          "video", "sample rendering", "--github-repo", "sample/forum"])
    issues = [{"title": f"Video question {i}", "html_url": f"https://example.org/questions/{i}",
               "created_at": stamp} for i in range(5)]
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(
        200, json=issues, request=httpx.Request("GET", a[0])))
    assert call(["scan", "forum"])["added"] == 5
    assert call(["scan", "forum"])["added"] == 0
    recs = call(["recommend"])["recommendations"]
    assert len(recs) == 3
    assert call(["recommend"])["recommendations"] == recs
    qid = recs[0]["id"]
    for _ in range(2):
        call(["log", qid, "answered", "manual receipt A"])
    call(["log", qid, "reader-question", "follow-up A"])
    call(["manual", "forum", "private-note-7", "redacted group question", stamp, "internal only"])
    candidate = call(["propose", "render", "Rendering walkthrough"])["candidate"]
    traces = call(["trace", candidate])
    assert len(traces) == 6 and sum(len(r["history"]) for r in traces) == 2
    topic = community.project_news.candidate(1, candidate)
    assert "redacted group question" not in topic["summary"] and topic["status"] == "pending"
    week = call(["weekly", stamp[:10]])
    assert week["answers"] == week["reader_followups"] == week["topics"] == 1
    assert week["wechat_new_followers"] is None and not week["reported_sources"]
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(
        503, request=httpx.Request("GET", a[0])))
    assert runner.invoke(community.app, ["--topic-id", "1", "scan", "forum"]).exit_code != 0
    assert call(["recommend"])["source_errors"]
