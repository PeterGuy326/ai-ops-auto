"""Read the bound GitHub account and repository traffic using the local gh login."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import re
import shutil
import subprocess

from ..core.db import session_scope
from ..core.models import Topic
from . import team, workflow


class GitHubError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _get(endpoint):
    executable = shutil.which("gh") or str(Path.home() / ".local/bin/gh")
    try:
        result = subprocess.run(
            [executable, "api", "--hostname", "github.com", "--method", "GET", endpoint],
            capture_output=True,
            text=True,
            timeout=25,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubError("本机 GitHub CLI 不可用或请求超时") from exc
    if result.returncode:
        status = re.search(r"HTTP (\d{3})", result.stderr)
        code = int(status[1]) if status else None
        raise GitHubError(f"GitHub 读取失败（{code or '请检查 gh 登录和网络'}）", code)
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise GitHubError("GitHub 返回的数据无法读取") from exc


def snapshot(topic_id=None):
    if topic_id is not None:
        from . import project_news
        with project_news.ledger(topic_id) as db:
            binding = project_news.setting(db, "binding")
            configured = db.execute("SELECT 1 FROM project_settings WHERE name='binding'").fetchone()
        path = project_news.directory(topic_id) / "github" / "account.json"
        if configured:
            data = workflow.load(path) if path.is_file() else None
            if data and data["topic_id"] == topic_id and data.get("repository") == binding["repository"]:
                return data
            return None
        legacy = snapshot()
        return legacy if legacy and legacy.get("topic_id") == topic_id else None
    path = workflow.root() / "github" / "account.json"
    return workflow.load(path) if path.is_file() else None


def _optional(endpoint):
    try:
        return _get(endpoint), None
    except GitHubError as exc:
        return None, str(exc)


def sync(repository=None, *, topic_id=None, expected_legacy_topic=None):
    directory = workflow.root() / "github"
    if topic_id is not None:
        from . import project_news
        directory = project_news.directory(topic_id) / "github"
        with project_news.ledger(topic_id) as db:
            repository = project_news.setting(db, "binding")["repository"]
            configured = db.execute("SELECT 1 FROM project_settings WHERE name='binding'").fetchone()
        if not repository:
            if not configured and (snapshot() or {}).get("topic_id") == topic_id:
                return sync(expected_legacy_topic=topic_id)
            raise GitHubError("请先在本项目的选题工作台绑定 GitHub 仓库")
    with workflow.exclusive(directory):
        previous = snapshot(topic_id) if topic_id is not None else snapshot()
        owner = None
        if topic_id is None:
            linked_team = team.read_team()
            if not linked_team:
                raise GitHubError("请先连接 Orca 工作群与平台专题")
            bound_id = linked_team["topic_id"]
            if expected_legacy_topic is not None and (
                bound_id != expected_legacy_topic or (previous or {}).get("topic_id") != expected_legacy_topic
            ):
                raise GitHubError("当前项目没有已认领的旧 GitHub 绑定")
        else:
            bound_id = topic_id
            owner, repository = repository.split("/")
        if not previous and not repository:
            raise GitHubError("请先在本机以 news sync-github --repository 仓库名 绑定主项目")
        name = repository or previous["repo"]["name"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
            raise GitHubError("需要 GitHub 仓库短名")
        user = _get("user")
        login = user["login"]
        if previous and previous["user_id"] != user["id"]:
            raise GitHubError("当前 gh 登录与已绑定的 GitHub 账号不同")
        full_name = f"{owner or login}/{name}"
        repo = _get(f"repos/{full_name}")
        if topic_id is None and (repo["owner"]["id"] != user["id"] or repo["private"]):
            raise GitHubError("主项目需要是该账号拥有的公开仓库")
        if previous and (topic_id is not None or not repository) and previous["repo"]["id"] != repo["id"]:
            raise GitHubError("同名仓库的 ID 已变化，请重新核对绑定")
        paths = {
            "views": f"repos/{full_name}/traffic/views",
            "clones": f"repos/{full_name}/traffic/clones",
            "pages": f"repos/{login}/{login}.github.io/pages",
            "profile_files": f"repos/{login}/{login}/contents",
            "open_work": f"repos/{full_name}/issues?state=open&sort=updated&direction=desc&per_page=5",
        }
        with ThreadPoolExecutor(max_workers=len(paths)) as pool:
            values = dict(zip(paths, pool.map(_optional, paths.values()), strict=True))
        pages = values["pages"][0] or {}
        files = values["profile_files"][0]
        now = datetime.now(UTC)
        days = [
            {"date": (now.date() - timedelta(days=offset)).isoformat()}
            for offset in range(7, 0, -1)
        ]
        data = {
            "topic_id": bound_id,
            "repository": full_name,
            "user_id": user["id"],
            "login": login,
            "profile_url": user["html_url"],
            "followers": user["followers"],
            "public_repos": user["public_repos"],
            "profile_readme": any(
                f["name"].lower() == "readme.md" and f["type"] == "file" and f.get("size", 0) > 0
                for f in files
            )
            if files is not None
            else None,
            "repo": {
                k: repo[k] for k in ("id", "name", "html_url", "stargazers_count", "forks_count")
            },
            "pages_url": pages.get("html_url"),
            "pages_status": pages.get("status"),
            "draft_target": f"{login}/{login}.github.io" if pages.get("html_url") else None,
            "open_work": [
                {
                    "title": w["title"],
                    "url": w["html_url"],
                    "number": w["number"],
                    "kind": "PR" if "pull_request" in w else "Issue",
                }
                for w in values["open_work"][0]
            ]
            if values["open_work"][0] is not None
            else None,
            "synced_at": now.isoformat(),
            "daily": days,
            "errors": {k: err for k, (_, err) in values.items() if err},
        }
        for key in ("views", "clones"):
            metric = values[key][0]
            by_date = {row["timestamp"][:10]: row["count"] for row in (metric or {}).get(key, [])}
            for day in days:
                day[key] = by_date.get(day["date"])
            data[key] = (
                {"count": metric["count"], "uniques": metric["uniques"]}
                if metric is not None
                else None
            )
        with session_scope() as session:
            topic = session.get(Topic, bound_id)
            if not topic:
                raise GitHubError("绑定的本机专题不存在")
            if topic_id is None and pages.get("html_url") and "github_pages" not in (topic.target_platforms or []):
                topic.target_platforms = [*(topic.target_platforms or []), "github_pages"]
        workflow.save(directory / "account.json", data)
        return data
