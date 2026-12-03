"""Contracts for owner-approved IM sends and authenticated assistant events."""

from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

Channel = Literal["dingtalk", "feishu", "wecom"]
AssistantChannel = Literal["dingtalk", "feishu", "wecom"]
Status = Literal["not_configured", "not_authorized", "sent", "failed", "unknown"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Message = Annotated[str, StringConstraints(min_length=1, max_length=4000, pattern=r"[^\s]")]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=160, pattern=r"^[^\s\x00-\x1f\x7f]+$")]


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Channel
    name: Label
    recipient: Identifier
    kind: Literal["user", "group"]

    @model_validator(mode="after")
    def validate_recipient(self):
        if self.channel == "feishu":
            prefix = "ou_" if self.kind == "user" else "oc_"
            if not self.recipient.startswith(prefix):
                raise ValueError("Feishu target requires the matching OpenAPI ID")
        if self.channel == "wecom" and (self.kind != "user" or any(
            c in self.recipient for c in "@|,"
        )):
            raise ValueError("WeCom requires a single internal application user ID")
        return self


class SendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Channel
    to: Label
    text: Message
    request_id: UUID | None = None
    context_tag: Label = "message"


class AssistantEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: AssistantChannel
    event_id: Identifier
    sender: Identifier
    text: Message
    context_tag: Literal["save", "note"] | None = None
    occurred_at: Annotated[str, StringConstraints(max_length=40)] | None = None


@dataclass(frozen=True)
class Receipt:
    status: Status
    code: str
    platform_id: str | None = None


class IMChannel(Protocol):
    def configured(self) -> bool: ...
    def send(self, target: Target, text: str, request_id: str) -> Receipt: ...
