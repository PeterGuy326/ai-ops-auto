"""Collect public stars for the explicitly authorized local gh identity."""

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from ...personal_im.inbound import record_taste
from ...personal_im.store import Store, timestamp


def api(*arguments: str) -> str:
    try:
        completed = subprocess.run(
            ["gh", "api", "--hostname", "github.com", *arguments], capture_output=True,
            encoding="utf-8", check=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        raise ValueError("GitHub API read failed; check the authorized gh login") from None
    return completed.stdout


def collect(data_dir: Path, owner: str, since: str = "") -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", owner):
        raise ValueError("invalid GitHub account")
    login = json.loads(api("/user")).get("login") or ""
    if login.lower() != owner.lower():
        raise ValueError("the gh account does not match the authorized owner")
    pages = json.loads(api(
        "--paginate", "--slurp", "-H", "Accept: application/vnd.github.star+json",
        "/user/starred?per_page=100&sort=created&direction=desc",
    ))
    added = 0
    with Store(data_dir).connect() as db:
        for page in pages:
            for star in page:
                repo = star["repo"]
                if repo.get("private") is not False or repo.get("visibility", "public") != "public":
                    continue
                occurred_at = timestamp(datetime.fromisoformat(star["starred_at"]))
                if occurred_at < since:
                    continue
                repo_id = str(repo["id"])
                _, inserted = record_taste(db, source="github", event_key=f"{login}:{repo_id}:{occurred_at}",
                                           occurred_at=occurred_at, details={
                    "owner": login, "source_id": repo_id, "authorization": "github_owner_public_star",
                    "url": repo["html_url"], "title": repo["full_name"], "author": repo["owner"]["login"],
                    "topics": repo.get("topics", []), "platform": "github", "action": "star",
                    "content_type": "repository", "capture_steps": 0,
                })
                added += inserted
    return {"added": added, "source": "github"}
