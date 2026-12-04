"""Archive messages the owner explicitly submits to an assistant."""

import hashlib
import json
import re
from datetime import datetime
from urllib.parse import urlsplit

from ..config import settings
from .base import AssistantEvent
from .router import SendConflict
from .store import Store, timestamp

_URL = re.compile(r"https?://[^\s<>“”\"'，。；！？、]+", re.IGNORECASE)
_ACTIONS = {"collect": "认可形式", "like": "认可内容", "repost": "认可观点", "star": "认可方法"}


def public_link(value: str) -> str:
    """Validate shared link shape. This module never makes requests to shared URLs."""
    if not value or any(ord(c) <= 32 for c in value) or "\\" in value:
        raise ValueError("invalid link")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in {None, 80, 443}):
        raise ValueError("invalid link")
    return value


def extract_links(text: str) -> list[str]:
    links = {}
    for match in _URL.finditer(text):
        value = match.group().rstrip("，。；！？、.,!]")
        while value.endswith(")") and value.count(")") > value.count("("):
            value = value[:-1]
        try:
            links[public_link(value)] = None
        except ValueError:
            continue
    return list(links)


def link_origin(url: str | None) -> tuple[str, str]:
    if not url:
        return "unknown", "text"
    host = urlsplit(url).hostname or ""
    for platform, kind, domains in (
        ("wechat", "article", ("mp.weixin.qq.com",)),
        ("wechat-channels", "video", ("channels.weixin.qq.com", "weixin.qq.com")),
        ("bilibili", "video", ("bilibili.com", "b23.tv")),
        ("douyin", "video", ("douyin.com",)),
        ("xiaohongshu", "post", ("xiaohongshu.com", "xhslink.com")),
        ("zhihu", "post", ("zhihu.com",)),
        ("toutiao", "article", ("toutiao.com",)),
        ("github", "repository", ("github.com",)),
    ):
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return platform, kind
    return host, "web"


def stable_id(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def record_taste(db, *, source: str, event_key: str, occurred_at: str, details: dict) -> tuple[str, bool]:
    record_id = stable_id(source, event_key)
    content = {**details, "action_label": _ACTIONS[details["action"]]}
    cursor = db.execute(
        """INSERT INTO taste_records
           (id, source, occurred_at, recorded_at, details) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(id) DO NOTHING""",
        (record_id, source, occurred_at, timestamp(), json.dumps(content, ensure_ascii=False, sort_keys=True)),
    )
    return record_id, cursor.rowcount == 1


def archive_assistant(event: AssistantEvent, principal: str, store: Store) -> dict:
    owner = settings.im_assistant_owners.get(event.channel)
    if not owner or event.sender != owner:
        raise PermissionError("assistant sender is not the configured owner")
    occurred_at = timestamp(datetime.fromisoformat(event.occurred_at)) if event.occurred_at else timestamp()
    urls = extract_links(event.text)
    tag = event.context_tag or ("save" if urls else "note")
    event_id = stable_id(event.channel, event.sender, event.event_id)
    fingerprint = stable_id(event.model_dump_json())
    provenance = {"source": event.channel, "source_id": event.event_id, "owner": event.sender,
                  "authorization": "owner_message_to_assistant", "fingerprint": fingerprint}
    if urls:
        provenance["url"] = urls[0]
    row = {
        "id": event_id, "channel": event.channel, "peer": event.sender, "direction": "in",
        "text": event.text, "sent_at": occurred_at, "context_tag": tag, "principal": principal,
        "status": "archived", "code": "stored", "platform_id": event.event_id, "details": provenance,
    }
    with store.connect() as db:
        previous, inserted = Store.insert_message(db, row)
        if previous["details"]["fingerprint"] != fingerprint:
            raise SendConflict("event_id was already used")
        if inserted and tag == "save":
            for index, url in enumerate(urls or [None]):
                platform, content_type = link_origin(url)
                key = f"{event_id}:{index}" if index else event_id
                record_taste(db, source=event.channel, event_key=key, occurred_at=occurred_at, details={
                    **provenance, "url": url, "action": "collect", "platform": platform,
                    "content_type": content_type, "title": None, "text": event.text, "capture_steps": 1,
                })
        return {"id": event_id, "status": "archived", "duplicate": not inserted, "target": tag}
