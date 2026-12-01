from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ai_ops.core.models import Base, Topic
from ai_ops.news import github_ops, project_news, workflow


def test_sync_binds_account_checks_identity_and_distinguishes_missing_traffic(
    tmp_path, monkeypatch
):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as session, session.begin():
            yield session

    with scope() as session:
        session.add(Topic(id=2, name="专题", category="tech", target_platforms=["zhihu"]))
    monkeypatch.setattr(github_ops, "session_scope", scope)
    monkeypatch.setattr(workflow, "root", lambda: tmp_path)
    workflow.save(tmp_path / "team.json", {"topic_id": 2})
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    routes = {
        "user": {
            "id": 1,
            "login": "writer",
            "html_url": "https://github.com/writer",
            "followers": 3,
            "public_repos": 4,
        },
        "repos/writer/project": {
            "owner": {"id": 1},
            "id": 33,
            "name": "project",
            "private": False,
            "html_url": "https://github.com/writer/project",
            "stargazers_count": 6,
            "forks_count": 2,
        },
        "repos/writer/project/traffic/views": {
            "count": 15,
            "uniques": 12,
            "views": [{"timestamp": yesterday + "T00:00:00Z", "count": 3}],
        },
        "repos/writer/project/traffic/clones": github_ops.GitHubError("HTTP 403", 403),
        "repos/writer/writer.github.io/pages": {
            "html_url": "https://writer.github.io/",
            "status": "built",
        },
        "repos/writer/writer/contents": [{"name": "README.md", "type": "file", "size": 120}],
        "repos/writer/project/issues?state=open&sort=updated&direction=desc&per_page=5": [],
    }

    def get(endpoint):
        value = routes[endpoint]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(github_ops, "_get", get)
    with pytest.raises(github_ops.GitHubError, match="绑定主项目"):
        github_ops.sync()
    first = github_ops.sync("project")
    assert first["clones"] is None and first["errors"] == {"clones": "HTTP 403"}
    assert first["daily"][-1] == {"date": yesterday, "views": 3, "clones": None}
    assert len(first["daily"]) == 7 and first["profile_readme"]
    assert first["open_work"] == [] and first["draft_target"] == "writer/writer.github.io"
    monkeypatch.setattr(project_news, "directory", lambda tid: tmp_path / "projects" / str(tid))
    project_news.save_binding(2, {**project_news.BINDING, "repository": "writer/project"})
    scoped = github_ops.sync(topic_id=2)
    assert scoped["repository"] == "writer/project" and github_ops.snapshot(2) == scoped
    assert github_ops.snapshot(1) is None
    project_news.save_binding(2, {**project_news.BINDING, "repository": "writer/another"})
    assert github_ops.snapshot(2) is None
    assert github_ops.snapshot() == first
    routes["repos/writer/project/traffic/clones"] = {"count": 0, "uniques": 0, "clones": []}
    routes["repos/writer/writer.github.io/pages"] = github_ops.GitHubError("HTTP 404", 404)
    second = github_ops.sync()
    assert second["clones"] == {"count": 0, "uniques": 0}
    assert second["draft_target"] is None
    with scope() as session:
        assert session.get(Topic, 2).target_platforms == ["zhihu", "github_pages"]
    routes["repos/writer/project"]["private"] = True
    with pytest.raises(github_ops.GitHubError, match="公开仓库"):
        github_ops.sync()
    routes["user"]["id"] = 99
    with pytest.raises(github_ops.GitHubError, match="账号不同"):
        github_ops.sync()
    assert github_ops.snapshot() == second
