"""Editorial-line review: does a draft package belong to the owner's content line?

The line itself lives in ``docs/editorial-line.md`` and is the single source of truth.
This module only (1) reads it, (2) asks the local model to judge a package against it,
(3) stores the verdict on every article of that package. Verdicts carry a hash of the
line, so editing the line invalidates earlier verdicts automatically.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from ..core.db import session_scope
from ..core.models import Article
from . import editorial

LINE_FILE = Path(__file__).resolve().parents[3] / "docs" / "editorial-line.md"
if not LINE_FILE.is_file():
    LINE_FILE = Path(sys.prefix) / "share/ai-ops-auto/docs/editorial-line.md"
REVIEW_KEY = "editorial_review"


class Verdict(BaseModel):
    """One package judged against the line."""

    conforms: bool = Field(description="整套稿是否符合路线")
    column: Literal["实测", "商业拆解", "快讯", "不符合路线"] = Field(description="归入的栏目")
    hands_on: str = Field(description="这篇里「我」亲手实跑的是什么；没有就写「无」")
    reason: str = Field(max_length=400, description="判定理由，引用路线里的条目")
    fix: str | None = Field(
        default=None, max_length=300, description="若能通过补一次实跑救回来，写怎么补；否则 null"
    )


def read_line() -> str:
    return LINE_FILE.read_text(encoding="utf-8")


def line_hash(line=None) -> str:
    return hashlib.sha256((read_line() if line is None else line).encode("utf-8")).hexdigest()[:12]


def _package_of(article: Article) -> str | None:
    news = (article.extra or {}).get("_tech_news")
    pkg = news.get("package") if isinstance(news, dict) else None
    return pkg if isinstance(pkg, str) and pkg else None


def _is_pipeline_draft(a: Article) -> bool:
    """Drafts the pipeline made. Archive imports of the owner's own posts are not reviewed."""
    return a.status == "draft" and _package_of(a) is not None


def packages() -> dict[str, list[Article]]:
    """Pipeline drafts grouped by package, each with a WeChat master if present."""
    with session_scope() as session:
        rows = session.scalars(select(Article).order_by(Article.id)).all()
    groups: dict[str, list[Article]] = {}
    for a in rows:
        if _is_pipeline_draft(a):
            groups.setdefault(_package_of(a), []).append(a)
    return groups


def master_of(group: list[Article]) -> Article | None:
    """The WeChat long-form is the master the other editions are adapted from."""
    return next(
        (a for a in group if "wechat_mp" in (a.target_platforms or []) and a.content_type == "long_article"),
        None,
    ) or next((a for a in group if a.content_type == "long_article"), None) or group[0]


def current(a: Article) -> dict | None:
    """The stored verdict if it was made against the line as it is now, else None."""
    review = (a.extra or {}).get(REVIEW_KEY)
    if isinstance(review, dict) and review.get("line_hash") == line_hash():
        return review
    return None


async def judge(group: list[Article], line=None) -> Verdict:
    """Ask the local model whether this package belongs to the line."""
    master = master_of(group)
    editions = [{"platform": p, "title": a.title, "chars": len(a.body or "")}
                for a in group for p in (a.target_platforms or [])]
    payload = {
        "路线": read_line() if line is None else line,
        "这套稿": {
            "母稿标题": master.title,
            "母稿正文": (master.body or "")[:6000],
            "其他版本": editions,
            "流程是否附带了本机实跑材料": any(
                isinstance((a.extra or {}).get("_tech_news"), dict)
                and bool((a.extra["_tech_news"] or {}).get("case"))
                for a in group
            ),
        },
    }
    system = (
        "你是内容路线审核员。只根据给定的「路线」文件判断「这套稿」是否符合它，不评价文笔。"
        "判定顺序与路线文件一致：先看能否归入三种栏目之一；归「实测」的必须有「我」亲手实跑的证据；"
        "踩中「不写」清单任一条即不符合。转述第三方报告、没有「我」、没有实跑的，即使数据准确也不符合。"
    )
    return await editorial.structured(Verdict, system, payload)


def record(group: list[Article], verdict: Verdict, line=None) -> dict:
    """Store the verdict on every article of the package. Returns the stored record."""
    stored = {
        **verdict.model_dump(),
        "line_hash": line_hash(line),
        "reviewed_at": datetime.now(UTC).isoformat(),
        "article_ids": [a.id for a in group],
    }
    with session_scope() as session, session.begin():
        for a in group:
            row = session.get(Article, a.id)
            extra = dict(row.extra or {})
            extra[REVIEW_KEY] = stored
            row.extra = extra
    return stored


async def review_all(only_stale: bool = True) -> dict:
    """Judge every pipeline package. With only_stale, skip packages already judged on this line."""
    line = read_line()
    out = {"line_hash": line_hash(line), "reviewed": [], "skipped": [], "failed": []}
    for pkg, group in packages().items():
        if only_stale and all(current(a) for a in group):
            out["skipped"].append({"package": pkg, "article_ids": [a.id for a in group],
                                   "conforms": current(group[0])["conforms"]})
            continue
        try:
            stored = record(group, await judge(group, line), line)
            out["reviewed"].append({"package": pkg, **stored})
        except Exception as exc:  # keep going; one package must not block the rest
            out["failed"].append({"package": pkg, "error": str(exc)[:200]})
    return out


def summary() -> dict:
    """What the platform shows: the line text, its hash, and each package's latest verdict."""
    rows = []
    with session_scope() as session:
        for pkg, group in packages().items():
            arts = [session.get(Article, a.id) for a in group]
            review = (arts[0].extra or {}).get(REVIEW_KEY)
            rows.append({
                "package": pkg,
                "article_ids": [a.id for a in arts],
                "title": master_of(arts).title,
                "created_at": min(a.created_at for a in arts).isoformat(),
                "verdict": review,
                "stale": not (isinstance(review, dict) and review.get("line_hash") == line_hash()),
            })
    rows.sort(key=lambda r: r["created_at"])
    return {"line": read_line(), "line_hash": line_hash(), "line_file": str(LINE_FILE), "packages": rows}
