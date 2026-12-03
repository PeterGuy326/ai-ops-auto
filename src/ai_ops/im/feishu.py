"""Receive explicit private shares via Feishu's official long-connection SDK."""

import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread

from ..config import settings
from . import store

log = logging.getLogger(__name__)


def content_text(kind: str, content: dict) -> str:
    if kind == "text":
        text = content.get("text")
        return text if isinstance(text, str) else ""
    if kind != "post":
        return ""
    post = content
    if "content" not in post:
        post = next((v for v in content.values() if isinstance(v, dict) and "content" in v), {})
    parts = [post.get("title")]
    lines = post.get("content")
    for line in lines if isinstance(lines, list) else []:
        if isinstance(line, list):
            for item in line:
                if isinstance(item, dict) and item.get("tag") in {"text", "a"}:
                    parts.extend([item.get("text"), item.get("href")])
    return "\n".join(part for part in parts if isinstance(part, str) and part.strip())


def private_message(envelope, app_id: str, allowed_open_ids, tenant_key: str | None = None):
    """Accept only the expected application's single-chat events from allowed users."""
    header = getattr(envelope, "header", None)
    if (
        not app_id
        or getattr(header, "app_id", None) != app_id
        or getattr(header, "event_type", None) != "im.message.receive_v1"
    ):
        return None
    if tenant_key and getattr(header, "tenant_key", None) != tenant_key:
        return None
    event = getattr(envelope, "event", None)
    if not event or not event.message or not event.sender:
        return
    message = event.message
    sender = event.sender
    if message.chat_type != "p2p" or sender.sender_type != "user":
        return
    if getattr(getattr(sender, "sender_id", None), "open_id", None) not in allowed_open_ids:
        return
    try:
        content = json.loads(message.content or "{}")
        if not isinstance(content, dict):
            return
        text = content_text(message.message_type, content)
        if not text.strip():
            return
        return store.Inbound(channel="feishu", message_id=message.message_id, text=text)
    except (ValueError, TypeError):
        log.warning("忽略格式无效的飞书消息")
        return


def on_message(envelope):
    delivery = private_message(envelope, settings.feishu_app_id, settings.feishu_allowed_open_ids)
    if delivery and store.links(delivery.text):
        store.receive(delivery, reply=True)


def reply_one(send) -> bool:
    now = int(time.time())
    with store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT d.id, d.message_id, d.reply_attempts, d.text
            FROM deliveries d
            WHERE d.channel='feishu' AND d.reply_at<=? ORDER BY d.reply_at,d.id LIMIT 1
        """,
            (now,),
        ).fetchone()
        if row is None:
            return False
        delay = min(3600, 30 * 2 ** min(row["reply_attempts"], 7))
        db.execute(
            "UPDATE deliveries SET reply_at=?,reply_attempts=reply_attempts+1 WHERE id=?",
            (now + delay, row["id"]),
        )
    message_id = row["message_id"]
    text = "已入参考库。" if store.links(row["text"]) else "已记入个人语料库。"
    # A crash after Feishu accepts the request can replay the same reply.
    token = str(uuid.uuid5(uuid.NAMESPACE_URL, f"feishu-reply/{message_id}"))
    try:
        send(message_id, text, token)
    except Exception:
        log.warning("飞书入库回执发送失败，稍后重试")
    else:
        with store.database() as db:
            db.execute("UPDATE deliveries SET reply_at=NULL WHERE id=?", (row["id"],))
    return True


def process_pending(send) -> bool:
    sent = reply_one(send)
    captured = store.capture_pending()
    return sent or captured


def listen():
    secret = settings.feishu_app_secret.get_secret_value()
    if not settings.feishu_app_id or not secret:
        raise ValueError("请在本机 .env 配置 FEISHU_APP_ID 和 FEISHU_APP_SECRET")
    if not any(value.strip() for value in settings.feishu_allowed_open_ids):
        raise ValueError("请在本机 .env 配置本人的 FEISHU_ALLOWED_OPEN_IDS")
    with app_listener_lock(settings.feishu_app_id):
        connect(settings.feishu_app_id, secret, on_message, process_pending)


@contextmanager
def app_listener_lock(app_id: str):
    """Prevent a second listener for this app across worktrees on this host."""
    import fcntl

    root = Path.home() / ".local/state/ai-ops/feishu-listeners"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = sha256(app_id.encode()).hexdigest()
    fd = os.open(root / key, os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w"):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("该飞书应用已有本机监听器") from exc
        yield


def connect(app_id, secret, on_message, process_pending, *, wake=None, next_retry=None):
    try:
        import lark_oapi as lark
        from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody
    except ImportError as exc:
        raise ValueError("请先运行 uv sync --extra feishu") from exc

    client = lark.Client.builder().app_id(app_id).app_secret(secret).timeout(5).build()

    def send(message_id, text, token):
        body = (
            ReplyMessageRequestBody.builder()
            .msg_type("text")
            .content(json.dumps({"text": text}, ensure_ascii=False))
            .uuid(token)
            .build()
        )
        request = ReplyMessageRequest.builder().message_id(message_id).request_body(body).build()
        response = client.im.v1.message.reply(request)
        if not response.success():
            raise RuntimeError(f"Feishu reply failed ({response.code})")

    stop = Event()

    def work():
        while not stop.is_set():
            if wake is not None:
                wake.wait(next_retry() if next_retry else None)
                wake.clear()
                if stop.is_set():
                    break
            try:
                while not stop.is_set() and process_pending(send):
                    pass
            except Exception as exc:
                log.error("处理飞书后台队列失败 (%s)", type(exc).__name__)
            if wake is None:
                stop.wait(1)

    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .build()
    )
    worker = Thread(target=work, daemon=True, name="feishu-library")
    worker.start()
    try:
        lark.ws.Client(app_id, secret, log_level=lark.LogLevel.ERROR, event_handler=handler).start()
    finally:
        stop.set()
        if wake is not None:
            wake.set()
        worker.join(timeout=2)
