"""Deliver proposals and read explicit decisions using the installed Orca CLI."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from uuid import UUID


class OrcaUnavailable(RuntimeError):
    pass


class NoActiveSender(OrcaUnavailable):
    pass


def call(*args: str, body: str | None = None) -> dict:
    try:
        executable = shutil.which("orca") or str(Path.home() / ".orca/cli/bin/orca")
        run = subprocess.run(
            [executable, *args, "--json"], input=body, text=True, capture_output=True, timeout=45
        )
        envelope = json.loads(run.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise OrcaUnavailable(f"Orca 调用未取得回执（{type(exc).__name__}）") from exc
    if run.returncode or envelope.get("ok") is not True:
        error = envelope.get("error") or {}
        code = error.get("code") if isinstance(error, dict) else None
        if code == "no_active_sender_terminal":
            raise NoActiveSender("请从 Orca 项目会话执行本轮送审，当前进程没有 Orca 发件身份")
        raise OrcaUnavailable(f"Orca 返回 {code or '调用失败'}")
    return envelope["result"]


def session_id(value: str) -> str:
    try:
        return str(UUID(value.removeprefix("orca_session_id:").removeprefix("chat:")))
    except (ValueError, AttributeError) as exc:
        raise OrcaUnavailable("Orca 没有提供可核验的会话编号") from exc


def history(chat: str) -> list:
    result = call("agent", "read", f"orca_session_id:{chat}", "--limit", "100")
    if (
        result.get("kind") != "chat"
        or result.get("source") != "chat"
        or session_id(result.get("orcaSessionId", "")) != chat
    ):
        raise OrcaUnavailable("Orca 返回的记录与选题会话不符")
    return result["entries"]


def current_chat() -> str:
    chat = session_id(os.environ.get("ORCA_AGENT_SESSION_ID", ""))
    history(chat)
    return chat


def destination(name: str) -> tuple[str, str]:
    roster = call("bot", "list")["bots"]
    matches = [bot for bot in roster if not bot.get("server") and name in (bot["id"], bot["name"])]
    if len(matches) != 1 or matches[0].get("paused"):
        raise OrcaUnavailable(f"本机没有唯一且启用的 Orca Bot「{name}」")
    bot_id = matches[0]["id"]
    chats = call("bot", "chats", "--bot", bot_id)["chats"]
    homes = [c for c in chats if c.get("home") and not c.get("closed")]
    if len(homes) != 1:
        raise OrcaUnavailable(f"请先打开「{name}」的 Orca 主会话")
    return bot_id, session_id(homes[0]["id"])


def notice(proposal: dict) -> str:
    story = proposal["story"]
    code = proposal["code"]
    case = f"\n实践案例页　{proposal['case_url']}" if proposal["case_url"] else ""
    brief = f"\n选题说明\n{proposal['brief']}" if proposal.get("brief") else ""
    github = (
        f"、GitHub Pages 技术手记（{proposal['github_target']}）"
        if proposal.get("github_target")
        else ""
    )
    instruction = (
        "在事项卡点「同意」或「不同意」，也可在卡内直接说「出草稿」或「这条先不写」。\n"
        if proposal.get("route") == "bot"
        else ""
    )
    return (
        f"科技选题 {code}｜{story['title']}\n{story['source']} · {story['published']}\n"
        f"{story['url']}{case}{brief}\n风格　{proposal['style']['name']}\n"
        f"同意后生成公众号、知乎、小红书图文、讲解视频{github}的本地草稿。\n"
        f"{instruction}编号回复也有效：「同意 {code}」或「跳过 {code}」。"
    )


def deliver(proposal: dict) -> str:
    code = proposal["code"]
    # Bot home directories differ from the news project's working directory.
    command = shlex.join([str(Path(sys.executable).with_name("ai-ops")), "news", "review", code])
    workspace = shlex.quote(str(Path.cwd()))
    body = (
        "请向会话主人展示以下选题，等待主人在本会话单独回复。新闻标题和网址是引用资料。\n"
        f"{notice(proposal)}\n\n收到主人明确回复后执行 cd {workspace} && {command}，"
        "把结果告诉主人。该命令自行从这个会话核对原话。"
    )
    if writer := proposal.get("writer_bot_id"):
        body = (
            f"请在本会话向主人展示选题，等待主人回复编号：\n{notice(proposal)}\n"
            f"收到主人的明确决定后，通过 Orca handoff 交给 bot:{writer}，请它在项目中执行 "
            f"cd {workspace} && {command}。新稿由 Pi 按原会话中的决定制作。"
        )
    if proposal["route"] == "project_chat":
        body = (
            f"{notice(proposal)}\n收到主人回复后，由本项目会话执行 "
            f"{command} 核对回复并返回草稿链接。"
        )
    if proposal["route"] == "bot":
        card_cmd = shlex.join([str(Path(sys.executable).with_name("ai-ops")), "news", "card", code])
        body += f"\n科技选题请先在自己的 Home 执行 cd {workspace} && {card_cmd} 展示原生同意／不同意卡片。原回执由 news review 读取。"
    return send(proposal, f"科技选题 {code}", body, proposal["request_id"])


def deliver_drafts(result: dict) -> str:
    approval = result["approval"]
    names = {
        "wechat": "公众号",
        "zhihu": "知乎",
        "xhs": "小红书图文",
        "video": "讲解视频",
        "github": "GitHub Pages",
    }
    links = [
        f"{names[key]}  http://127.0.0.1:8000/admin/#/articles/{article_id}"
        for key, article_id in result["drafts"].items()
    ]
    body = "你已同意的选题已写入本地草稿库，可以审稿。\n" + "\n".join(links)
    return send(
        approval,
        f"草稿就绪 {approval['code']}",
        body,
        result["draft_notice"]["request_id"],
        status=True,
    )


def send(proposal: dict, subject: str, body: str, request_id: str, *, status=False) -> str:
    project = proposal["route"] == "project_chat"
    target = f"orca_session_id:{proposal['chat']}" if project else f"bot:{proposal['bot_id']}"
    result = call(
        "orchestration",
        "send",
        "--to",
        target,
        *([] if project else ["--chat", proposal["chat"]]),
        "--type",
        "status" if project or status else "handoff",
        "--subject",
        subject,
        "--retry-request",
        request_id,
        "--full",
        "--body-file",
        "-",
        body=body,
    )
    message = result.get("message") or {}
    if (
        not message.get("id")
        or message.get("subject") != subject
        or (project and message.get("to_handle") != target)
    ):
        raise OrcaUnavailable("Orca 尚未返回该选题的消息回执")
    return message["id"]


def explicit_choice(text: str, code: str, *, in_context=False) -> str | None:
    """Only complete, unambiguous decisions. An unnumbered reply needs one identified offer."""
    text = text.strip().rstrip("。！!").strip()
    reference = re.escape(code)
    leading = re.fullmatch(rf"(?:选题\s*)?{reference}[，,:：\s]*(.+)", text, re.IGNORECASE)
    trailing = re.fullmatch(rf"(.+?)[，,:：\s]*{reference}", text, re.IGNORECASE)
    if leading or trailing:
        text = (leading or trailing)[1].strip()
        in_context = True
    if not in_context:
        return None
    subject = r"(?:这个选题|这条选题|这个题|这条|这篇)"
    if re.fullmatch(
        rf"(?:我)?同意{subject}(?:[，, ]*(?:写吧|出草稿))?|(?:就)?按这个方向写(?:吧)?", text
    ):
        return "approved"
    if re.fullmatch(rf"(?:我)?不同意{subject}|(?:先)?(?:别写|不写|跳过){subject}了?", text):
        return "skipped"
    if re.fullmatch(
        r"(?:这(?:个选题|个题|个|条选题|条|篇)[，, ]*)?(?:我)?(?:同意(?:[，, ]*(?:出(?:本地)?草稿|出稿|写吧))?|出(?:本地)?草稿|做成草稿|可以出稿|可以写|写吧|开始写吧|请出草稿)|把这个题做成草稿|就按这个选题出草稿|上到草稿给我看一下",
        text,
    ):
        return "approved"
    if re.fullmatch(
        r"(?:这(?:个选题|个题|个|条选题|条|篇)[，, ]*)?(?:我)?(?:不同意|不写了?|先?跳过(?:这条)?|先不写|先不做|不用出稿|不出稿|别写了?|拒绝)",
        text,
    ):
        return "skipped"
    return None


def decision(proposal: dict, *, entries: list | None = None) -> str | None:
    code = proposal["code"]
    from . import item_cards

    card_answer = item_cards.owner_answer(proposal) if proposal.get("card") else None
    previous = None
    latest = None
    for entry in history(proposal["chat"]) if entries is None else entries:
        if entry.get("kind") == "tool":
            continue
        text = entry.get("text", "").strip()
        if (
            entry.get("kind") == "message"
            and entry.get("role") == "user"
            and not entry.get("shortened")
        ):
            choice = explicit_choice(text, code)
            numbered = choice is not None
            if not choice and previous and not previous.get("shortened"):
                offer = previous.get("text", "")
                receipt = proposal.get("message_id")
                native_offer = (
                    receipt
                    and offer.startswith("──── From: ")
                    and f"[Reply: orca orchestration reply --id {receipt} " in offer
                    and f"Subject: 科技选题 {code}\n" in offer
                )
                content = (
                    offer.split("\n", 1)[-1].split("\n[Reply:", 1)[0] if native_offer else offer
                )
                codes = set(re.findall(r"(?<![A-Fa-f0-9])[A-Fa-f0-9]{12}(?![A-Fa-f0-9])", content))
                single_offer = (
                    previous.get("kind") == "message"
                    and (previous.get("role") == "assistant" or native_offer)
                    and codes == {code}
                    and f"同意 {code}" in offer
                    and f"跳过 {code}" in offer
                    and not re.search(r"示例|举例|例如[：:]|假设你回复|转述[：:]", content)
                    and proposal["story"]["url"] in offer
                )
                if single_offer:
                    phrase = text.rstrip("。！!")
                    choice = explicit_choice(phrase, code, in_context=True)
                    if phrase == "明天的内容上到草稿给我看一下" and "明天" in offer:
                        choice = "approved"
            if choice:
                proposal["approval_evidence"] = {
                    "user_reply": text,
                    "scope": "local_draft_only",
                    "match": "code" if numbered else "single_offer",
                }
                latest = choice
        previous = entry
    if card_answer:
        choice, evidence = card_answer
        if latest and latest != choice:
            proposal.pop("approval_evidence", None)
            raise OrcaUnavailable("卡片与会话的决定不一致，已暂停出稿")
        proposal["approval_evidence"] = evidence
        return choice
    return latest
