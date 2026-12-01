"""Project-scoped writing settings shared by the editor and Agent clients."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy.orm import Session

from ..agent_contract.digest import canonical_sha256
from ..core.models import ProjectWritingProfile, Topic, WritingVoice


class WritingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    audience: str = Field(default="", max_length=2000)
    columns: list[Annotated[str, StringConstraints(min_length=1, max_length=128)]] = Field(
        default_factory=list, max_length=40
    )
    instructions: str = Field(default="", max_length=20000)
    roles: str = Field(default="", max_length=4000)
    default_voice: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None

    @field_validator("columns")
    @classmethod
    def distinct_columns(cls, values):
        return list(dict.fromkeys(values))


def writing_context(db: Session, topic_id: int) -> dict:
    row = db.get(ProjectWritingProfile, topic_id)
    if row is not None:
        return WritingSettings.model_validate(row.settings).model_dump()
    topic = db.get(Topic, topic_id)
    if topic is None:
        raise LookupError("项目不存在")
    persona = topic.persona or {}
    audience = persona.get("audience") if isinstance(persona, dict) else None
    return WritingSettings(audience=audience[:2000] if isinstance(audience, str) else "").model_dump()


def default_voice(db: Session, topic_id: int, context: dict) -> WritingVoice | None:
    version = context.get("default_voice")
    voice = db.get(WritingVoice, version) if version else None
    return voice if voice and voice.topic_id == topic_id else None


def review_version(article, context) -> str:
    return canonical_sha256({"title": article.title, "body": article.body, "project": context})


def has_review_rules(context) -> bool:
    return bool(context["audience"] or context["columns"] or context["instructions"])
