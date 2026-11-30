"""Connect the local content topic to the editorial group's Orca handoffs."""

from collections import defaultdict
from datetime import UTC, datetime
import re

from sqlalchemy import select

from ..core.db import session_scope
from ..core.models import Topic
from . import orca, workflow

NAME = "AI 商业本体论"
ROLES = {
    "科技选题": "召集与选题送审",
    "商业本体研究员": "商业决策与待验证假设",
    "商业案例核验员": "一手来源与案例核验",
    "科技主笔": "经批准的多平台草稿",
}


def read_team():
    path = workflow.root() / "team.json"
    return workflow.load(path) if path.exists() else None


def belongs_to_home(proposal, team):
    return (
        team
        and proposal.get("route") == "bot"
        and proposal.get("chat") == team["lead_home"]
        and proposal.get("bot_id") == team["lead_bot_id"]
    )


def members():
    roster = orca.call("bot", "list")["bots"]
    result = {}
    for name, role in ROLES.items():
        bots = [b for b in roster if b["name"] == name and not b.get("server")]
        if len(bots) != 1:
            raise orca.OrcaUnavailable(f"未找到唯一的本机成员「{name}」")
        bot = bots[0]
        chats = orca.call("bot", "chats", "--bot", bot["id"])["chats"]
        active = [chat for chat in chats if not chat.get("closed")]
        home = [chat["id"] for chat in active if chat.get("home")]
        group = [
            chat["id"]
            for chat in active
            if chat["title"] == NAME and chat["id"].startswith("bot-group-member-")
        ]
        if len(home) != 1 or len(group) != 1:
            raise orca.OrcaUnavailable(f"无法确认「{name}」的群成员身份")
        result[name] = {
            "name": name,
            "role": role,
            "id": bot["id"],
            "home": home[0],
            "group_chat": group[0],
            "paused": bool(bot.get("paused")),
        }
    return result


def handoffs(entries, staff):
    authors = {staff[name]["home"]: name for name in ("商业本体研究员", "商业案例核验员")}
    notes = defaultdict(dict)
    for entry in entries:
        if entry.get("kind") != "message" or entry.get("role") != "user" or entry.get("shortened"):
            continue
        lines = entry.get("text", "").splitlines()
        if len(lines) < 4 or not lines[1].startswith("Subject: "):
            continue
        header = re.fullmatch(
            r"──── From: ORCA_SESSION_ID:([0-9A-Fa-f-]+) \(orca_session_id:([0-9a-f-]+)\) \(status\) ────",
            lines[0],
        )
        if not header or header[1].lower() != header[2] or header[2] not in authors:
            continue
        codes = set(re.findall(r"(?<![0-9A-Fa-f])[A-Fa-f0-9]{12}(?![0-9A-Fa-f])", lines[1]))
        if len(codes) != 1:
            continue
        body = []
        for line in lines[2:]:
            if line.startswith(("[Payload:", "[Reply:", "[For your information:", "────────")):
                break
            body.append(line)
        note = "\n".join(body).strip()
        if note:
            notes[codes.pop().upper()][authors[header[2]]] = note
    return notes


def sync():
    directory = workflow.root()
    with workflow.exclusive(directory / "team-sync"):
        staff = members()
        notes = handoffs(orca.history(staff["科技主笔"]["home"]), staff)
        previous = read_team()
        with session_scope() as session:
            topic = session.get(Topic, previous["topic_id"]) if previous else None
            if topic is None:
                topic = session.scalar(select(Topic).where(Topic.name == NAME))
            if topic is None:
                topic = Topic(
                    name=NAME,
                    category="tech",
                    keywords=["AI", "商业本体论"],
                    target_platforms=["wechat_mp", "zhihu", "xiaohongshu", "wechat_video"],
                )
                session.add(topic)
                session.flush()
            topic_id = topic.id
        team = {
            "name": NAME,
            "topic_id": topic_id,
            "members": list(staff.values()),
            "lead_home": staff["科技选题"]["home"],
            "lead_bot_id": staff["科技选题"]["id"],
            "synced_at": datetime.now(UTC).isoformat(),
        }
        for path in directory.glob("*/proposal.json"):
            proposal = workflow.load(path)
            if proposal["code"] not in notes or not belongs_to_home(proposal, team):
                continue
            with workflow.exclusive(path.parent):
                proposal = workflow.load(path)
                if proposal.get("topic_id") not in (None, topic_id):
                    continue
                if "topic_id" not in proposal and (path.parent / "manifest.json").exists():
                    continue
                proposal["topic_id"] = topic_id
                proposal.setdefault("team_research", {}).update(notes[proposal["code"]])
                workflow.save(path, proposal)
        workflow.save(directory / "team.json", team)
    return view()


def view():
    team = read_team()
    if not team:
        return {"team": None, "items": []}
    items = []
    for path in workflow.root().glob("*/proposal.json"):
        p = workflow.load(path)
        if p.get("topic_id") != team["topic_id"]:
            continue
        manifest = path.parent / "manifest.json"
        drafts = workflow.load(manifest)["drafts"] if manifest.exists() else {}
        items.append(
            {
                "code": p["code"],
                "title": p["story"]["title"],
                "source": p["story"]["source"],
                "url": p["story"]["url"],
                "created": p["created_at"],
                "status": p["status"],
                "card_number": p.get("card", {}).get("number")
                if p.get("card", {}).get("question_event")
                else None,
                "brief": p.get("brief"),
                "github_target": p.get("github_target"),
                "research": p.get("team_research", {}),
                "drafts": drafts,
            }
        )
    return {
        "team": {key: team[key] for key in ("name", "topic_id", "synced_at")}
        | {
            "members": [
                {key: m[key] for key in ("name", "role", "paused")} for m in team["members"]
            ]
        },
        "items": sorted(items, key=lambda item: item["created"], reverse=True),
    }
