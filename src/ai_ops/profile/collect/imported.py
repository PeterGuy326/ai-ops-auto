"""Import an explicitly authorized owner action export, without scraping accounts."""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ...personal_im.base import Identifier, Label
from ...personal_im.inbound import link_origin, public_link, record_taste
from ...personal_im.store import Store, timestamp


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Identifier
    action: Literal["collect", "like", "repost"]
    occurred_at: datetime
    url: str = Field(max_length=2048)
    title: Label
    author: Label | None = None
    topics: list[Label] = Field(default_factory=list, max_length=20)


def collect(data_dir: Path, path: Path, platform: str, owner: str, since: str = "") -> dict:
    if platform not in {"bilibili", "zhihu", "toutiao"} or not owner.strip():
        raise ValueError("select the authorized export platform and account")
    with path.open("rb") as stream:
        data = stream.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("the authorized export exceeds 8 MiB")
    actions = TypeAdapter(list[Action]).validate_json(data)
    added = 0
    with Store(data_dir).connect() as db:
        for action in actions:
            url = public_link(action.url)
            origin, content_type = link_origin(url)
            if origin != platform:
                raise ValueError("export links must belong to the authorized platform")
            occurred_at = timestamp(action.occurred_at)
            if occurred_at < since:
                continue
            _, inserted = record_taste(
                db, source=f"{platform}_export", event_key=f"{owner}:{action.id}", occurred_at=occurred_at,
                details={
                    **action.model_dump(exclude={"id", "occurred_at"}), "source_id": action.id,
                    "owner": owner, "authorization": "owner_authorized_export", "platform": origin,
                    "content_type": content_type, "capture_steps": 1,
                },
            )
            added += inserted
    return {"added": added, "source": f"{platform}_export"}
