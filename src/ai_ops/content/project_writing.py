"""Project-scoped writing settings shared by the editor and Agent clients."""

from typing import Annotated, Literal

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
    writing_agent: Literal["codex_cli"] | None = None
    default_voice: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None

    @field_validator("columns")
    @classmethod
    def distinct_columns(cls, values):
        return list(dict.fromkeys(values))


def writing_context(db: Session, topic_id: int) -> dict:
    row = db.get(ProjectWritingProfile, topic_id)
    if row is not None:
        return WritingSettings.model_validate(row.settings).model_dump(exclude={"writing_agent"})
    topic = db.get(Topic, topic_id)
    if topic is None:
        raise LookupError("项目不存在")
    persona = topic.persona or {}
    audience = persona.get("audience") if isinstance(persona, dict) else None
    return WritingSettings(audience=audience[:2000] if isinstance(audience, str) else "").model_dump(exclude={"writing_agent"})


def writing_agent(db: Session, topic_id: int):
    row = db.get(ProjectWritingProfile, topic_id)
    return row.settings.get("writing_agent") if row else None


def project_model_options(db: Session, topic_id: int) -> dict:
    if writing_agent(db, topic_id) == "codex_cli":
        from .codex_voice import CodexVoiceDriver
        return {"driver": CodexVoiceDriver()}
    return {}


def default_voice(db: Session, topic_id: int, context: dict) -> WritingVoice | None:
    version = context.get("default_voice")
    voice = db.get(WritingVoice, version) if version else None
    return voice if voice and voice.topic_id == topic_id else None


def is_project_news(article):
    extra = article.extra or {}
    candidate = extra.get("candidate_angle")
    return bool(extra.get("project_news") or (isinstance(candidate, dict) and candidate.get("candidate_id")))


def review_context(db, article):
    context = writing_context(db, article.topic_id)
    if is_project_news(article):
        from ..news.editorial_line import read_line

        context["editorial_line"] = read_line()
    return context


def require_news_review(db, article):
    if not is_project_news(article):
        return
    from ..core.models import ArticleEditorial

    history = db.get(ArticleEditorial, article.id)
    verdict = (history.record if history else {}).get("writing_review")
    if not verdict or verdict["version"] != review_version(article, review_context(db, article)):
        raise ValueError("这篇新闻还没通过当前内容路线审核，请到「内容路线」审核")
    if not verdict["conforms"]:
        raise ValueError("这篇新闻不符合内容路线，请修改后重审")


def review_version(article, context) -> str:
    return canonical_sha256({"title": article.title, "body": article.body, "project": context})


def has_review_rules(context) -> bool:
    return bool(context["audience"] or context["columns"] or context["instructions"])
