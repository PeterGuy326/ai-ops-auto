from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
from pathlib import Path

import typer

news_app = typer.Typer(help="科技 RSS、Pi 多平台草稿、风格和数据复盘")


def show(data):
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


@news_app.command("check-writing-samples")
def check_writing_samples_command(
    sample: list[Path] = typer.Option(
        ..., "--sample", exists=True, dir_okay=False, help="代表作全文，每篇传一次"
    ),
    draft: Path = typer.Option(..., exists=True, dir_okay=False, help="独立对照稿的初稿全文"),
    final: Path = typer.Option(..., exists=True, dir_okay=False, help="对应的人工定稿全文"),
):
    """在本机核对写作验收样本，输出文件名、非空白字符数和内容哈希。"""
    from .writing_samples import check_writing_samples

    try:
        result = check_writing_samples(sample, draft, final)
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    show(result)


@news_app.command("sync-team")
def sync_team():
    """将 Orca 工作群及带选题编号的研究交接同步到本机内容平台。"""
    from .team import sync

    show(sync())


@news_app.command("sync-github")
def sync_github(repository: str | None = None):
    """用本机 gh 登录同步账号、公开主项目及 GitHub Pages 信息。"""
    from .github_ops import GitHubError, sync

    try:
        show(sync(repository))
    except GitHubError as exc:
        raise typer.BadParameter(str(exc)) from exc


@news_app.command("bind-chat")
def bind_chat():
    """把以后新选题的通知绑定到当前 Orca 项目会话。"""
    from .workflow import bind_chat as bind

    show(bind())


@news_app.command("bind-bot")
def bind_bot(name: str, writer: str | None = None):
    """将新选题固定到已创建的原生 Bot 主会话，可指定协作主笔。"""
    from .workflow import bind_chat

    show(bind_chat(name, writer))


@news_app.command("add-case")
def add_case(
    code: str,
    note: Path = typer.Option(..., exists=True, dir_okay=False),
    image: Path | None = typer.Option(None, exists=True, dir_okay=False),
):
    """将真实实践记录与可选原图附在一条选题上。"""
    from .workflow import attach_case

    try:
        show(attach_case(code, note, image))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@news_app.command()
def scan(hours: int = typer.Option(48, min=1), query: str = ""):
    """查看官方新闻候选、发布时间、来源与排序分。"""
    from .workflow import scan as fetch

    stories, errors = asyncio.run(fetch(hours, query))
    show({"sources_failed": errors, "stories": [s.summary(datetime.now(UTC)) for s in stories]})


@news_app.command()
def produce(
    query: str = typer.Option(...),
    hours: int = typer.Option(48, min=1),
    style: Path | None = None,
    case_url: str | None = None,
    here: bool = typer.Option(False, "--here", help="由当前 Orca 会话展示并核对这条选题"),
):
    """按标题选择一条送审，收到对应 Orca 会话的同意后才制作草稿。"""
    from ..config import settings
    from .style import read_style
    from .workflow import produce as build, scan

    async def run():
        stories, errors = await scan(hours, query)
        if not stories:
            raise typer.BadParameter(f"该时间范围无匹配标题。来源错误 {errors}")
        return await build(
            stories[0], read_style(style or settings.tech_news_style), case_url, here=here
        )

    show(asyncio.run(run()))


@news_app.command("card")
def offer_card(code: str):
    """从选题 Bot 的原 Home 新建或找回该题的原生同意／不同意卡片。"""
    from .workflow import card

    try:
        result = card(code)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    show(result)
    if result.get("error"):
        raise typer.Exit(1)


@news_app.command()
def review(
    code: str,
    retry_delivery: bool = typer.Option(
        False, "--retry-delivery", help="重试回执不明的投递，复用原 Orca 请求编号"
    ),
):
    """核对该选题的 Orca 会话。收到同意就制作，收到跳过就关闭。"""
    from .workflow import review as check

    try:
        result = asyncio.run(check(code, retry_delivery=retry_delivery))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    show(result)


@news_app.command()
def offer(
    story_id: str,
    here: bool = typer.Option(False, "--here", help="在当前 Orca 会话展示并核对选题"),
    brief: Path | None = typer.Option(
        None, exists=True, dir_okay=False, help="随选题送审的研究说明（UTF-8）"
    ),
):
    """从本机订阅账本按新闻 ID 投递选题，仅送审。"""
    from .sources import Story, ledger
    from .style import read_style
    from .workflow import root, produce
    from ..config import settings

    with ledger(root()) as db:
        rows = db.execute(
            "SELECT s.* FROM stories s JOIN feeds f ON f.name=s.source WHERE f.enabled=1 ORDER BY first_seen,source"
        )
        story = next((s for row in rows if (s := Story(**dict(row))).key == story_id), None)
    if not story:
        raise typer.BadParameter("未在已启用的订阅中找到这条新闻")
    try:
        result = asyncio.run(
            produce(
                story,
                read_style(settings.tech_news_style),
                offer_only=True,
                here=here,
                brief=brief.read_text(encoding="utf-8") if brief else None,
            )
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    show(result)


@news_app.command()
def watch(draft: bool = typer.Option(False, "--draft/--scan-only"), once: bool = False):
    """每十分钟扫描，--draft 同时发送选题并制作已获同意的草稿。"""
    from ..config import settings
    from .workflow import poll

    async def run():
        while True:
            started = asyncio.get_running_loop().time()
            try:
                await poll(draft=draft)
            except Exception as exc:
                if once:
                    raise
                typer.echo(f"本轮失败，将于下轮重试 ({type(exc).__name__})", err=True)
            if once:
                return
            elapsed = asyncio.get_running_loop().time() - started
            await asyncio.sleep(max(0, settings.tech_news_poll_minutes * 60 - elapsed))

    asyncio.run(run())


@news_app.command("learn-style")
def learn_style(
    meeting: str = typer.Option(...),
    confirmed_speaker: str = typer.Option(...),
    name: str = typer.Option(...),
    profile: str = "",
):
    """从已确认归属的钉钉发言标签，在本机提取三套风格的版本文件。"""
    from .style import learn_style as learn
    from .workflow import root

    typer.echo(str(learn(meeting, confirmed_speaker, name, profile, root() / "styles")))


@news_app.command()
def analyze(days: int = typer.Option(30, min=1, max=90)):
    """根据已发布作品的 24 小时同窗指标生成 Pi 复盘。"""
    from .editorial import analyze as review

    show(asyncio.run(review(days)))


@news_app.command("sources")
def sources():
    """列出订阅清单、启用状态、上次检查及错误。"""
    from .sources import ledger
    from .workflow import root

    with ledger(root()) as db:
        show(
            [
                dict(row)
                for row in db.execute(
                    "SELECT name,url,enabled,last_check,last_error FROM feeds ORDER BY name"
                )
            ]
        )


@news_app.command("subscribe")
def subscribe(name: str, url: str):
    """验证并订阅指定的官方 RSS/Atom；同名同网址可重新启用。"""
    from .sources import subscribe as add
    from .workflow import root

    asyncio.run(add(root(), name, url))
    typer.echo(f"已订阅 {name}")


@news_app.command("unsubscribe")
def unsubscribe(name: str):
    """停止检查指定来源，保留过往报道与草稿。"""
    from .sources import ledger
    from .workflow import root

    with ledger(root()) as db:
        result = db.execute("UPDATE feeds SET enabled=0 WHERE name=?", (name,))
        if not result.rowcount:
            raise typer.BadParameter("未找到该订阅名称")
    typer.echo(f"已停用 {name}")


@news_app.command("accounts")
def accounts():
    """列出本机各平台的账号健康状态和最近探活时间。"""
    from sqlalchemy import select
    from ..core.db import session_scope
    from ..core.models import Account

    with session_scope() as session:
        show(
            [
                {
                    "id": a.id,
                    "platform": a.platform,
                    "nickname": a.nickname,
                    "health": a.health,
                    "last_check_utc": a.last_health_check_at.isoformat()
                    if a.last_health_check_at
                    else None,
                }
                for a in session.scalars(select(Account).order_by(Account.platform, Account.id))
            ]
        )


@news_app.command()
def desk(days: int = typer.Option(7, min=1, max=90)):
    """按本地自然日查看近况、选题、成稿和同窗指标。"""
    from .desk import snapshot

    show(snapshot(days))


@news_app.command()
def due():
    """Orca 自动化预检，发现待送审或新决定返回 0，空闲返回 1。"""
    from .workflow import due as check

    if asyncio.run(check()):
        typer.echo("有可处理的选题")
        return
    typer.echo("本轮无需唤醒")
    raise typer.Exit(1)
