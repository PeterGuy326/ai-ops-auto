from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import os
import tempfile

from sqlalchemy import select

from ..config import settings
from ..content.distributor import stage_to_library
from ..core.db import require_database_at_head, session_scope
from ..core.enums import ContentType, Platform
from ..core.models import Article, Topic
from . import editorial, media, orca
from .sources import Story, discover, ledger
from .style import read_style


def root() -> Path:
    return (settings.data_dir / "outputs" / "tech-news").resolve()


def save(path: Path, data: dict):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(f.name, path)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def bind_chat(bot: str | None = None, writer: str | None = None):
    if bot:
        bot_id, chat = orca.destination(bot)
        binding = {"route": "bot", "bot": bot, "bot_id": bot_id, "chat": chat}
        if writer:
            writer_id, _ = orca.destination(writer)
            if writer_id == bot_id:
                raise ValueError("选题与主笔需要两个不同的 Bot")
            binding["writer_bot_id"] = writer_id
        orca.history(chat)
    else:
        binding = {"route": "project_chat", "chat": orca.current_chat()}
    root().mkdir(parents=True, exist_ok=True)
    save(root() / "notification.json", binding)
    return binding


@contextmanager
def exclusive(directory: Path):
    # A separate local SQLite lock per package releases on process exit (also under Windows).
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / ".lock.db", timeout=0)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield


def package_dir(story: Story, style: dict, case_url: str | None) -> Path:
    suffix = sha256(json.dumps([style["version"], case_url]).encode()).hexdigest()[:10]
    return root() / f"{story.published[:10]}-{story.key}-{suffix}"


class ProjectRequired(ValueError):
    """A legacy proposal can wait for its operator to confirm a project."""


def default_project():
    path = root() / "project.json"
    return load(path)["topic_id"] if path.is_file() else None


def validate_project(session, topic_id):
    if type(topic_id) is not int or topic_id < 1 or session.get(Topic, topic_id) is None:
        raise ValueError("选题绑定的创作项目不存在")
    return topic_id


def bind_project(session, topic_id):
    validate_project(session, topic_id)
    with exclusive(root() / "project-binding"):
        save(root() / "project.json", {"topic_id": topic_id})
    return {"topic_id": topic_id}


def resolve_proposal_project(session, path, proposal, requested=None):
    recorded = proposal.get("topic_id")
    if recorded is not None and requested is not None and requested != recorded:
        raise ValueError("选题已属于其他项目")
    # Imported or partially recovered files must agree with already staged articles.
    owners = set(session.scalars(select(Article.topic_id).where(
        Article.extra["_tech_news"]["package"].as_string() == path.parent.name,
        Article.extra["_tech_news"]["source_url"].as_string() == proposal["story"]["url"],
    ).distinct()))
    if recorded is None and not owners:
        from .team import belongs_to_home, read_team

        team = read_team()
        if team and team.get("topic_id") and belongs_to_home(proposal, team):
            owners.add(team["topic_id"])
    recorded = recorded if recorded is not None else requested
    if len(owners) > 1 or (owners and recorded is not None and recorded not in owners):
        raise ValueError("旧稿包的已有稿件归属与选定项目冲突，请核对")
    recorded = next(iter(owners), recorded)
    if recorded is None:
        if not proposal.get("needs_project"):
            proposal["needs_project"] = True
            save(path, proposal)
        raise ProjectRequired(f"请先在旧新闻工作台为选题 {proposal['code']} 选所属项目，或运行 news claim-project {proposal['code']} --topic-id 项目编号")
    validate_project(session, recorded)
    if proposal.get("topic_id") != recorded or proposal.get("needs_project"):
        proposal.pop("needs_project", None)
        proposal["topic_id"] = recorded
        save(path, proposal)
    return recorded


def claim_project(session, code, topic_id):
    path = proposal_path(code)
    with exclusive(path.parent):
        proposal = load(path)
        owner = resolve_proposal_project(session, path, proposal, topic_id)
        return {"code": proposal["code"], "topic_id": owner}


def stage(
    directory: Path,
    story: Story,
    editions,
    style: dict,
    shots: list[Path],
    topic_id: int | None = None,
    github_target: str | None = None,
) -> dict:
    with session_scope() as session:
        if topic_id is None:
            raise ProjectRequired("请先为选题确认所属项目再入库")
        validate_project(session, topic_id)
        existing = session.scalars(select(Article).where(
            Article.extra["_tech_news"]["package"].as_string() == directory.name,
            Article.extra["_tech_news"]["source_url"].as_string() == story.url,
        )).all()
        if any(a.topic_id != topic_id for a in existing):
            raise ValueError("这个旧稿包已在其他项目入库，请核对项目归属")
        if existing:
            return {a.extra["_tech_news"]["edition"]: a.id for a in existing}
        manifests = [
            ("wechat", Platform.WECHAT_MP, ContentType.LONG_ARTICLE, editions.wechat),
            ("zhihu", Platform.ZHIHU, ContentType.LONG_ARTICLE, editions.zhihu),
            ("xhs", Platform.XIAOHONGSHU, ContentType.IMAGE_TEXT, editions.xhs),
            ("video", Platform.WECHAT_VIDEO, ContentType.VIDEO, editions.wechat),
        ]
        if github_target:
            if editions.github is None:
                raise ValueError("已送审的 GitHub 技术手记缺少正文")
            manifests.append(
                ("github", Platform.GITHUB_PAGES, ContentType.LONG_ARTICLE, editions.github)
            )
        ids = {}
        for edition, platform, kind, copy in manifests:
            body = (
                copy.body if edition != "video" else "\n".join(c.narration for c in editions.cards)
            )
            images = [str(p) for p in shots] if edition == "xhs" else []
            public_fields = {}
            if edition == "wechat":
                images = [str(directory / "cover.jpg")]
                public_fields["content_source_url"] = story.url
            # 长文版配原文的图，直接用源文件，不套任何容器：先取原文插图，没有再取网页截图。
            if edition in ("wechat", "zhihu", "github"):
                for name in ("source-figure.png", "source.png"):
                    figure = directory / name
                    if figure.is_file():
                        images.append(str(figure))
                        break
            if edition in ("wechat", "zhihu", "github") and (directory / "case.png").is_file():
                images.append(str(directory / "case.png"))
            a = stage_to_library(
                session,
                topic_id=topic_id,
                title=copy.title,
                content_type=kind,
                body=body + f"\n\n来源：{story.url}",
                target_platforms=[platform],
                image_paths=images,
                video_paths=[str(directory / "briefing.mp4")] if edition == "video" else [],
                extra={
                    **public_fields,
                    "_tech_news": {
                        "news_id": story.key,
                        "package": directory.name,
                        "edition": edition,
                        "style_version": style["version"],
                        "source_url": story.url,
                        **(
                            {"github_target": github_target}
                            if edition == "github" and github_target
                            else {}
                        ),
                    },
                },
            )
            ids[edition] = a.id
        return ids


def proposal_status(proposal: dict) -> dict:
    return {
        "status": proposal["status"],
        "code": proposal["code"],
        "route": proposal["route"],
        "approval_chat": proposal.get("chat"),
        "title": proposal["story"]["title"],
        "needs_project": bool(proposal.get("needs_project")),
        "topic_id": proposal.get("topic_id"),
        "notice": orca.notice(proposal),
        **({"card": proposal["card"]} if proposal.get("card") else {}),
        **({"error": proposal["error"]} if proposal.get("error") else {}),
    }


def check_proposal(path: Path, proposal: dict, here: bool, retry_delivery: bool):
    # Store the destination before sending. Retries keep the same chat and Orca request UUID.
    try:
        proposal.pop("error", None)
        if proposal["status"] in ("approved", "skipped"):
            return
        if not proposal.get("chat"):
            binding_path = root() / "notification.json"
            binding = load(binding_path) if binding_path.exists() else {}
            group_member = os.getenv("ORCA_AGENT_SESSION_ID", "").startswith("bot-group-member-")
            use_bot_home = binding.get("route") == "bot" and group_member
            local_chat = orca.current_chat() if here and not use_bot_home else None
            if local_chat and (binding.get("route") != "bot" or local_chat != binding.get("chat")):
                proposal.update(chat=local_chat, route="current_chat", status="awaiting_reply")
            elif binding:
                proposal["chat"] = orca.session_id(binding["chat"])
                proposal["route"] = binding.get("route", "project_chat")
                if proposal["route"] == "bot":
                    proposal.update(
                        bot=binding["bot"], bot_id=binding["bot_id"], notify_drafts=True
                    )
                    if binding.get("writer_bot_id"):
                        proposal["writer_bot_id"] = binding["writer_bot_id"]
                if local_chat:
                    proposal["status"] = "awaiting_reply"
            else:
                proposal["bot_id"], proposal["chat"] = orca.destination(proposal["bot"])
            from .team import belongs_to_home, read_team

            team = read_team()
            if belongs_to_home(proposal, team):
                if proposal.get("topic_id") not in (None, team["topic_id"]):
                    raise ValueError("所选项目与 Orca 送审团队归属不一致，请核对绑定")
                proposal["topic_id"] = team["topic_id"]
                from .github_ops import snapshot

                account = snapshot()
                if (
                    account
                    and account["topic_id"] == team["topic_id"]
                    and account.get("draft_target")
                ):
                    proposal["github_target"] = account["draft_target"]
            save(path, proposal)
        if proposal["status"] == "delivery_uncertain":
            choice = orca.decision(proposal)
            if choice:
                proposal.update(status=choice, decided_at=datetime.now(UTC).isoformat())
            elif retry_delivery:
                proposal["status"] = "not_sent"
        if proposal["status"] == "not_sent":
            # A process exit between send and receipt leaves delivery_uncertain on disk.
            proposal["status"] = "delivery_uncertain"
            save(path, proposal)
            proposal["message_id"] = orca.deliver(proposal)
            proposal["status"] = "awaiting_reply"
            save(path, proposal)
        if proposal["status"] == "awaiting_reply":
            choice = orca.decision(proposal)
            if choice:
                proposal.update(status=choice, decided_at=datetime.now(UTC).isoformat())
    except orca.NoActiveSender as exc:
        proposal["status"] = "not_sent"
        proposal["error"] = str(exc)
    except orca.OrcaUnavailable as exc:
        proposal["error"] = str(exc)
    save(path, proposal)


def send_draft_notice(path: Path, result: dict, retry: bool):
    notice = result.get("draft_notice")
    if (
        not notice
        or notice["status"] == "sent"
        or (notice["status"] == "delivery_uncertain" and not retry)
    ):
        return result
    notice.update(status="delivery_uncertain")
    save(path, result)
    try:
        notice["message_id"] = orca.deliver_drafts(result)
    except orca.NoActiveSender as exc:
        notice.update(status="pending", error=str(exc))
    except orca.OrcaUnavailable as exc:
        notice["error"] = str(exc)
    else:
        notice["status"] = "sent"
        notice.pop("error", None)
    save(path, result)
    return result


async def produce(
    story: Story,
    style: dict,
    case_url: str | None = None,
    *,
    here=False,
    offer_only=False,
    retry_delivery=False,
    brief: str | None = None,
    topic_id: int | None = None,
) -> dict:
    if brief is not None:
        brief = brief.strip()
        if not 1 <= len(brief) <= 1500:
            raise ValueError("选题说明须为 1 到 1500 字")
    directory = package_dir(story, style, case_url)
    with exclusive(directory):
        path = directory / "proposal.json"
        proposal = load(path) if path.exists() else None
        receipt = directory / "manifest.json"
        if topic_id is not None:
            with session_scope() as session:
                validate_project(session, topic_id)
                if proposal:
                    resolve_proposal_project(session, path, proposal, topic_id)
                elif receipt.exists():
                    raise ValueError("旧成稿缺少原选题记录，无法确认项目归属")
        if (
            brief is not None
            and (proposal or receipt.exists())
            and (proposal or {}).get("brief") != brief
        ):
            raise ValueError("这个选题已登记，须沿用原送审说明")
        if receipt.exists():
            result = load(receipt)
            return (
                result
                if offer_only
                else await asyncio.to_thread(send_draft_notice, receipt, result, retry_delivery)
            )
        if proposal is None:
            owner = topic_id if topic_id is not None else default_project()
            if owner is not None:
                with session_scope() as session:
                    validate_project(session, owner)
            proposal = {
                "code": uuid4().hex[:12].upper(),
                "request_id": str(uuid4()),
                "status": "not_sent",
                "route": "bot",
                "bot": settings.tech_news_orca_bot,
                "created_at": datetime.now(UTC).isoformat(),
                "story": asdict(story),
                "style": {key: style[key] for key in ("name", "version", "modes")},
                "case_url": case_url,
                **({"topic_id": owner} if owner is not None else {}),
                **({"brief": brief} if brief else {}),
            }
            save(path, proposal)
        await asyncio.to_thread(check_proposal, path, proposal, here, retry_delivery)
        if (
            here
            and proposal["route"] == "bot"
            and proposal["status"] == "awaiting_reply"
            and proposal.get("chat") == os.getenv("ORCA_AGENT_SESSION_ID", "").lower()
            and not proposal.get("error")
        ):
            await asyncio.to_thread(ensure_card, path, proposal)
        if offer_only or proposal["status"] != "approved":
            return proposal_status(proposal)
        require_database_at_head()
        with session_scope() as session:
            owner = resolve_proposal_project(session, path, proposal)
        # Resume the exact source, case and editorial profile shown to the owner.
        story = Story(**proposal["story"])
        style, case_url = proposal["style"], proposal["case_url"]
        start = directory / "story.json"
        if not start.exists():
            save(start, {"story": asdict(story), "started": datetime.now(UTC).isoformat()})
        start_at = datetime.fromisoformat(load(start)["started"])
        provenance = directory / "source.json"
        if not provenance.exists() or not (directory / "source.png").exists():
            source = await media.capture(story, directory, case_url)
            save(provenance, source)
        source = load(provenance)
        copy_file = directory / "editions.json"
        case = source.get("case", {}).get("evidence")
        case_input = directory / "case-input"
        if case_input.exists():
            case = (case_input / "evidence.md").read_text(encoding="utf-8")
        if copy_file.exists():
            editions = editorial.Editions.model_validate(load(copy_file))
        else:
            stats = editorial.performance(topic_id=owner)
            editions = await editorial.write_editions(
                story,
                source["evidence"],
                style,
                stats,
                **({"case_evidence": case} if case else {}),
                **({"brief": proposal["brief"]} if proposal.get("brief") else {}),
                **(
                    {"research": proposal["team_research"]} if proposal.get("team_research") else {}
                ),
            )
            save(copy_file, editions.model_dump())
        if proposal.get("github_target"):
            if editions.github is None:
                editions.github = await editorial.write_github(
                    editions.wechat, story, source["evidence"], case
                )
                save(copy_file, editions.model_dump())
            editorial.write_copy(directory, "github", editions.github, story)
        case_image = directory / "case-input" / "case.png"
        if case_image.is_file():
            import shutil

            shutil.copyfile(case_image, directory / "case.png")
        for name in ("wechat", "zhihu", "xhs"):
            editorial.write_copy(directory, name, getattr(editions, name), story)
        (directory / "storyboard.md").write_text(
            f"# {editions.wechat.title}\n\n母稿见 [公众号稿](wechat.md)。\n\n"
            + "\n\n".join(
                f"## {i}. {c.heading}\n\n竖屏展示 [第 {i} 张实物图卡](card-{i:02}.png)，"
                f"按旁白时长停留，保留截图原貌。\n\n画面文字：{c.text}\n\n口播：{c.narration}"
                for i, c in enumerate(editions.cards, 1)
            )
        )
        shots = await asyncio.to_thread(media.cards, directory, editions, story)
        video_meta = directory / "video.json"
        if not (directory / "briefing.mp4").is_file() or not video_meta.is_file():
            duration = await asyncio.to_thread(media.render_video, directory, editions, shots)
            save(video_meta, {"narration_seconds": duration})
        ids = stage(
            directory,
            story,
            editions,
            style,
            shots,
            owner,
            proposal.get("github_target"),
        )
        now = datetime.now(UTC)
        deadline = datetime.fromisoformat(story.published) + timedelta(hours=2)
        result = {
            "package": str(directory),
            "topic_id": owner,
            "source": story.url,
            "published": story.published,
            "first_seen": story.first_seen,
            "approval": {k: proposal[k] for k in ("route", "code", "chat", "decided_at")},
            "started": start_at.isoformat(),
            "finished": now.isoformat(),
            "processing_seconds": round((now - start_at).total_seconds(), 1),
            "publication_deadline": deadline.isoformat(),
            "within_2h_of_source": now <= deadline,
            "style": style["name"],
            "version": style["version"],
            "drafts": ids,
            "cards": len(shots),
            **load(video_meta),
        }
        if proposal.get("bot_id"):
            result["approval"]["bot_id"] = proposal["bot_id"]
        if proposal.get("github_target"):
            result["approval"]["github_target"] = proposal["github_target"]
        if proposal.get("approval_evidence"):
            result["approval"]["evidence"] = proposal["approval_evidence"]
        if proposal.get("card"):
            result["approval"]["card"] = proposal["card"]
        if proposal["route"] == "project_chat" or (
            proposal.get("notify_drafts")
            and os.environ.get("ORCA_AGENT_SESSION_ID", "").lower() != proposal["chat"]
        ):
            result["draft_notice"] = {"status": "pending", "request_id": str(uuid4())}
        save(receipt, result)
        return await asyncio.to_thread(send_draft_notice, receipt, result, False)


def proposal_path(code: str) -> Path:
    matches = [
        path for path in root().glob("*/proposal.json") if load(path)["code"] == code.upper()
    ]
    if len(matches) != 1:
        raise ValueError("未找到唯一匹配的选题编号")
    return matches[0]


def attach_case(code: str, note: Path, image: Path | None):
    from PIL import Image
    from shutil import rmtree

    directory = proposal_path(code).parent
    with exclusive(directory):
        proposal = load(directory / "proposal.json")
        if (
            (directory / "story.json").exists()
            or proposal["status"] == "skipped"
            or proposal.get("case_url")
        ):
            raise ValueError("请选择尚未开始制作、开放且未绑定案例页的选题")
        if note.stat().st_size > 32000:
            raise ValueError("实践记录最大 32 KB")
        evidence = note.read_text(encoding="utf-8").strip()
        if not 1 <= len(evidence) <= 8000:
            raise ValueError("实践记录应为 1 至 8000 字")
        temp = Path(tempfile.mkdtemp(dir=directory))
        try:
            (temp / "evidence.md").write_text(evidence, encoding="utf-8")
            if image:
                if image.stat().st_size > 20000000:
                    raise ValueError("案例图最大 20 MB")
                with Image.open(image) as im:
                    if im.width * im.height > 24000000:
                        raise ValueError("案例图最大 2400 万像素")
                    im.convert("RGB").save(temp / "case.png")
            target = directory / "case-input"
            if target.exists():
                if {f.name: f.read_bytes() for f in temp.iterdir()} != {
                    f.name: f.read_bytes() for f in target.iterdir()
                }:
                    raise ValueError("该选题已有不同的实践记录")
            else:
                temp.rename(target)
            return {"code": proposal["code"], "case": str(target)}
        finally:
            if temp.exists():
                rmtree(temp)


def ensure_card(path: Path, proposal: dict):
    from . import item_cards

    try:
        item_cards.ensure(proposal, lambda: save(path, proposal))
    except orca.OrcaUnavailable as exc:
        proposal["error"] = str(exc)
        save(path, proposal)


def card(code: str) -> dict:
    path = proposal_path(code)
    with exclusive(path.parent):
        proposal = load(path)
        if not (path.parent / "manifest.json").exists():
            if proposal["status"] not in ("approved", "skipped") and (
                proposal.get("route") != "bot" or proposal.get("chat") != orca.current_chat()
            ):
                raise ValueError("请科技选题在原送审 Home 建卡")
            check_proposal(path, proposal, False, False)
            if proposal["status"] == "awaiting_reply" and not proposal.get("error"):
                ensure_card(path, proposal)
        return proposal_status(proposal)


async def review(code: str, *, retry_delivery=False, topic_id=None) -> dict:
    p = load(proposal_path(code))
    return await produce(
        Story(**p["story"]), p["style"], p["case_url"], retry_delivery=retry_delivery, topic_id=topic_id
    )


async def scan(hours: float, query: str = ""):
    return await discover(root(), hours, query)


async def scan_queue(draft: bool):
    from ..observability import get_logger

    log = get_logger(__name__)
    now = datetime.now(UTC)
    stories, errors = await scan(2 if draft else 48)
    root().mkdir(parents=True, exist_ok=True)
    save(
        root() / "latest.json",
        {
            "scanned": now.isoformat(),
            "errors": errors,
            "stories": [s.summary(now) for s in stories],
        },
    )
    if errors:
        log.warning("科技 RSS 部分不可用 %s", errors)
    if not draft:
        return []
    style = read_style(settings.tech_news_style)
    # Persist every new candidate before rendering one. A burst survives the two-hour feed filter.
    for story in stories:
        directory = package_dir(story, style, None)
        if (directory / "manifest.json").exists() or (directory / "queued.json").exists():
            continue
        directory.mkdir(parents=True, exist_ok=True)
        save(directory / "queued.json", {"story": asdict(story)})
    with ledger(root()) as db:
        enabled = {row["name"] for row in db.execute("SELECT name FROM feeds WHERE enabled=1")}
    pending = {}
    for file in [
        *root().glob("*/queued.json"),
        *root().glob("*/proposal.json"),
        *root().glob("*/story.json"),
    ]:
        if (file.parent / "manifest.json").exists():
            continue
        proposal_file = file.parent / "proposal.json"
        record = load(proposal_file if proposal_file.exists() else file)
        if record.get("status") == "skipped":
            continue
        story = Story(**record["story"])
        profile, case = record.get("style", style), record.get("case_url")
        if story.source in enabled and file.parent == package_dir(story, profile, case):
            pending[file.parent] = (story, profile, case)
    return sorted(pending.values(), key=lambda item: (item[0].published, -item[0].score(now)))


def pending_draft_notices():
    for path in root().glob("*/manifest.json"):
        if load(path).get("draft_notice", {}).get("status") == "pending":
            yield path


async def due():
    """Orca schedule precheck. Fetch and queue first, wake only for actionable work."""
    history_by_chat = {}
    candidates = await scan_queue(True)
    if next(pending_draft_notices(), None):
        return True
    for story, profile, case in candidates:
        directory = package_dir(story, profile, case)
        path = directory / "proposal.json"
        if not path.exists():
            return True
        proposal = load(path)
        if proposal["status"] == "not_sent":
            return True
        if proposal["status"] == "approved":
            if proposal.get("needs_project"):
                continue
            failure = directory / "failure.json"
            if not failure.exists() or datetime.fromisoformat(
                load(failure)["retry_at"]
            ) <= datetime.now(UTC):
                return True
        elif chat := proposal.get("chat"):
            try:
                if chat not in history_by_chat:
                    history_by_chat[chat] = await asyncio.to_thread(orca.history, chat)
                if orca.decision(proposal, entries=history_by_chat[chat]):
                    return True
            except orca.OrcaUnavailable:
                continue
    return False


async def poll(*, draft=True):
    from ..observability import get_logger

    now = datetime.now(UTC)
    log = get_logger(__name__)
    candidates = await scan_queue(draft)
    if draft:
        for manifest in pending_draft_notices():
            try:
                with exclusive(manifest.parent):
                    await asyncio.to_thread(send_draft_notice, manifest, load(manifest), False)
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc):
                    raise
    approved = []
    for story, profile, case in candidates:
        try:
            state = await produce(story, profile, case, offer_only=True)
        except ValueError as exc:
            log.warning("选题 %s 等待核对：%s", story.key, exc)
            continue
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            continue
        if state.get("error"):
            log.warning("选题 %s 等待 Orca：%s", state["code"], state["error"])
        if state.get("status") == "approved" and not state.get("needs_project"):
            approved.append((story, profile, case))
    for story, profile, case in approved:
        directory = package_dir(story, profile, case)
        if (directory / "manifest.json").exists():
            continue
        failure = directory / "failure.json"
        if failure.exists() and load(failure)["retry_at"] > now.isoformat():
            continue
        try:
            result = await produce(story, profile, case)
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            continue
        except ProjectRequired as exc:
            log.info("%s", exc)
            continue
        except Exception as exc:
            log.warning("热点 %s 出稿失败 %s", story.key, type(exc).__name__)
            attempts = load(failure)["attempts"] + 1 if failure.exists() else 1
            save(
                failure,
                {
                    "attempts": attempts,
                    "error": type(exc).__name__,
                    "retry_at": (
                        now + timedelta(minutes=min(360, 10 * 2 ** min(attempts, 5)))
                    ).isoformat(),
                },
            )
            continue
        if "drafts" in result:
            break


def schedule_news():
    if settings.tech_news_enabled:
        from ..scheduler.queue import queue

        queue.schedule_cron(
            f"*/{settings.tech_news_poll_minutes} * * * *", poll, job_id="tech-news"
        )
