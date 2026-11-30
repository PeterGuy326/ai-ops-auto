"""Issue Orca item questions and verify the owner's answer against the pinned event."""

from . import orca


def question(code, github_target=None):
    if github_target:
        return f"选题 {code} 要制作含 GitHub Pages 技术手记（{github_target}）的五份本地草稿吗?"
    return f"选题 {code} 要制作四份本地草稿吗?"


def check_item(p, item):
    card = p.get("card", {})
    if not (
        p.get("route") == "bot"
        and item.get("uid")
        and item.get("number")
        and item.get("title") == f"科技选题 {p['code']}"
        and item.get("owner", {}).get("botId") == p["bot_id"]
        and item.get("chat", {}).get("id") == p["chat"]
        and card.get("uid", item["uid"]) == item["uid"]
        and card.get("number", item["number"]) == item["number"]
    ):
        raise orca.OrcaUnavailable("事项与送审的选题、Bot 或会话不符")


def timeline(p):
    number = str(p["card"]["number"])
    after = []
    events = []
    while True:
        result = orca.call("bot", "item", "show", number, *after)
        item = result["item"]
        check_item(p, item)
        batch = result["events"]
        if not batch:
            if events and events[-1]["id"] == item["lastEventId"]:
                break
            raise orca.OrcaUnavailable("事项事件不完整")
        if after and int(batch[0]["id"][1:]) <= int(after[-1][1:]):
            raise orca.OrcaUnavailable("事项事件分页未向前推进")
        events.extend(batch)
        if events[-1]["id"] == item["lastEventId"]:
            break
        after = ["--after", events[-1]["id"]]
    return item, events


def asked(p, events):
    matched = []
    for e in events:
        actor = e.get("actor", {})
        ask = e.get("data", {}).get("ask", {})
        questions = ask.get("questions", [])
        if (
            e["kind"] != "commented"
            or actor.get("kind") != "bot"
            or actor.get("botId") != p["bot_id"]
            or actor.get("chatId") != p["chat"]
            or len(questions) != 1
            or p["story"]["url"] not in ask.get("context", "").splitlines()
        ):
            continue
        q = questions[0]
        if (
            q.get("prompt") == question(p["code"], p.get("github_target"))
            and not q.get("multi")
            and [option.get("label") for option in q.get("options", [])] == ["同意", "不同意"]
        ):
            matched.append(e["id"])
    pinned = p["card"].get("question_event")
    if len(matched) > 1 or (pinned and matched != [pinned]):
        raise orca.OrcaUnavailable("事项提问事件与绑定记录不符")
    return matched[0] if matched else None


def find_item(p, title):
    matches = []
    cursor = []
    while True:
        listing = orca.call(
            "bot",
            "item",
            "list",
            "--bot",
            p["bot_id"],
            "--chat",
            p["chat"],
            "--link",
            p["story"]["url"],
            "--all",
            "--limit",
            "100",
            *cursor,
        )
        matches.extend(item for item in listing["items"] if item["title"] == title)
        if not listing.get("nextCursor"):
            break
        cursor = ["--cursor", listing["nextCursor"]]
    if len(matches) > 1:
        raise orca.OrcaUnavailable("该选题存在多个关联事项，请核对")
    return matches[0] if matches else None


def ensure(p, persist):
    if p.get("route") != "bot" or orca.current_chat() != p["chat"]:
        raise orca.OrcaUnavailable("请科技选题在原送审 Home 建卡")
    if not p.get("card"):
        title = f"科技选题 {p['code']}"
        item = find_item(p, title)
        if not item:
            orca.call(
                "bot",
                "item",
                "add",
                "--title",
                title,
                "--link",
                p["story"]["url"],
                "--description",
                p["story"]["title"],
            )
            item = find_item(p, title)
            if not item:
                raise orca.OrcaUnavailable("尚未读到该选题的事项回执")
        check_item(p, item)
        p["card"] = {"number": item["number"], "uid": item["uid"]}
        persist()
    item, events = timeline(p)
    ask_id = asked(p, events)
    if not ask_id:
        if item["status"] not in ("planned", "working") or any(
            e.get("data", {}).get("ask") for e in events
        ):
            raise orca.OrcaUnavailable("已有事项未处于可发起此次提问的状态")
        orca.call(
            "bot",
            "item",
            "set",
            str(item["number"]),
            "--expected-version",
            str(item["version"]),
            "--status",
            "needs-you",
            "--comment",
            orca.notice(p),
            "--ask",
            question(p["code"], p.get("github_target")),
            "--option",
            "同意",
            "--option",
            "不同意",
        )
        _, events = timeline(p)
        ask_id = asked(p, events)
        if not ask_id:
            raise orca.OrcaUnavailable("尚未读到已发出的原生提问事件")
    p["card"]["question_event"] = ask_id
    persist()


def owner_answer(p):
    _, events = timeline(p)
    ask_id = asked(p, events)
    if not ask_id:
        return None
    p["card"]["question_event"] = ask_id
    active = False
    for e in events:
        if e["id"] == ask_id:
            active = True
            continue
        data = e.get("data", {})
        if not active:
            continue
        if data.get("ask") or (e["kind"] == "status" and data.get("to") in ("done", "canceled")):
            break
        if (
            e["kind"] != "commented"
            or e.get("actor", {}).get("kind") != "owner"
            or data.get("answers") != ask_id
            or data.get("plain")
            or data.get("skipped")
        ):
            continue
        text = data.get("text", "").strip()
        choice = orca.explicit_choice(text, p["code"], in_context=True)
        if choice:
            return choice, {
                "match": "item_answer",
                "item_uid": p["card"]["uid"],
                "item_number": p["card"]["number"],
                "question_event": ask_id,
                "answer_event": e["id"],
                "user_reply": text,
                "scope": "local_draft_only",
            }
    return None
