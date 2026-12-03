"""Private, idempotent storage for an explicitly submitted iOS share."""

import base64
import binascii
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, model_validator

from .base import Label, Message
from .inbound import link_origin, public_link, record_taste, stable_id
from .router import SendConflict
from .store import Store, timestamp

MAX_COVER_BYTES = 160 * 1024


class MobileShare(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Literal["ios"]
    share_id: UUID
    target: Literal["taste", "corpus"]
    authorized: StrictBool
    url: Annotated[str, StringConstraints(max_length=2048)] | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)] | None = None
    source_app: Label | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)] | None = None
    cover_jpeg: Annotated[str, StringConstraints(max_length=(MAX_COVER_BYTES + 2) // 3 * 4)] | None = None
    text: Message | None = None
    own_text: StrictBool = False

    @model_validator(mode="after")
    def check_selection(self):
        if not self.authorized:
            raise ValueError("explicit share authorization is required")
        if self.url:
            public_link(self.url)
        if self.target == "taste" and (not self.url or self.text is not None or self.own_text):
            raise ValueError("taste shares require a link and optional metadata")
        if self.target == "corpus" and (not self.own_text or not self.text or self.cover_jpeg is not None):
            raise ValueError("corpus shares require explicitly acknowledged original text")
        if self.cover_jpeg is not None:
            try:
                cover = base64.b64decode(self.cover_jpeg, validate=True)
            except (ValueError, binascii.Error):
                raise ValueError("invalid JPEG cover encoding") from None
            if not 4 <= len(cover) <= MAX_COVER_BYTES or not (
                cover.startswith(b"\xff\xd8") and cover.endswith(b"\xff\xd9")
            ):
                raise ValueError("cover must be a bounded JPEG preview")
        return self


def archive_share(share: MobileShare, principal: str, store: Store) -> dict:
    share_id = str(share.share_id)
    stable = stable_id("ios", share_id)
    payload = share.model_dump_json()
    fingerprint = stable_id(payload)
    received_at = timestamp()
    platform, content_type = link_origin(share.url)
    details = {
        "owner": principal, "authorization": "explicit_ios_share", "source_id": share_id,
        "source_app": share.source_app, "url": share.url, "title": share.title, "reason": share.reason,
        "platform": platform, "content_type": content_type, "has_cover": share.cover_jpeg is not None,
        "capture_steps": 1,
    }
    with store.connect() as db:
        cursor = db.execute("""
            INSERT INTO mobile_shares (id, principal, fingerprint, payload, received_at)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING
        """, (stable, principal, fingerprint, payload, received_at))
        duplicate = cursor.rowcount == 0
        if duplicate:
            prior = db.execute("SELECT principal, fingerprint FROM mobile_shares WHERE id = ?", (stable,)).fetchone()
            if prior["principal"] != principal or prior["fingerprint"] != fingerprint:
                raise SendConflict("share_id was already used")
        elif share.target == "taste":
            record_taste(db, source="ios", event_key=stable, occurred_at=received_at,
                         details={**details, "action": "collect"})
        else:
            Store.insert_message(db, {
                "id": stable, "channel": "ios", "peer": principal, "direction": "in", "text": share.text,
                "sent_at": received_at, "context_tag": "own_comment", "principal": principal,
                "status": "archived", "code": "stored", "platform_id": share_id, "details": details,
            })
    return {"id": stable, "status": "archived", "duplicate": duplicate, "target": share.target}
