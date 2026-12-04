import json
from uuid import uuid4
from pathlib import Path

import typer

im_app = typer.Typer(help="接收私聊消息，管理参考资料入库任务。")
reference_app = typer.Typer(help="收藏外部内容到本地参考库。")


@reference_app.command("add")
def add_reference(url: str):
    """收藏一条公开网页链接。"""
    from . import store

    if store.links(url) != [url]:
        raise typer.BadParameter("请输入一条完整的 HTTP(S) 链接")
    result = store.receive(store.Inbound(channel="cli", message_id=str(uuid4()), text=url))
    for entry_id in result["ids"]:
        store.capture(entry_id)
        typer.echo(f"已入参考库 #{entry_id}")


@im_app.command("listen-feishu")
def listen_feishu():
    """连接飞书自建机器人，接收私聊并发送入库回执。"""
    from .feishu import listen

    try:
        listen()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


@im_app.command("capture-pending")
def capture_pending():
    """补抓队列中等待网页快照的链接。"""
    from .store import capture_pending

    count = 0
    while capture_pending():
        count += 1
    typer.echo(f"已处理 {count} 个链接")


@im_app.command("import-text")
def import_text(
    entry_id: int,
    file: Path = typer.Argument(..., exists=True, dir_okay=False),
    title: str = typer.Option("", help="原文章标题"),
):
    """将从原文复制的 UTF-8 正文补到指定的缺失快照。"""
    from .store import database

    try:
        with file.open(encoding="utf-8-sig") as src:
            text = src.read(65537).strip()
            if not text or len(text) > 65536 or src.read(1):
                raise ValueError("正文须为 1 至 65536 字")
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(f"读取正文失败（{exc}）", param_hint="FILE") from exc
    with database() as db:
        snapshot = {"title": title.strip(), "text": text, "source": "user_supplied"}
        changed = db.execute(
            """UPDATE entries SET status='captured',snapshot=?
               WHERE id=? AND action='forward' AND status='unavailable'
               AND id NOT IN (SELECT entry_id FROM removed_entries)""",
            (json.dumps(snapshot, ensure_ascii=False), entry_id),
        ).rowcount
    if not changed:
        raise typer.BadParameter("找不到待补正文的链接条目", param_hint="ENTRY_ID")
    typer.echo(f"已为 #{entry_id} 补录 {len(text)} 字")
