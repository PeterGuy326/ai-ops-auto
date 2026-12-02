"""Versioned wire models for project-scoped manuscript authoring."""

from datetime import date, datetime
from pathlib import PureWindowsPath
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from ..content.markdown_images import MAX_ARTICLE_IMAGES
from .schemas import (
    MAX_STAGE_BODY_BYTES,
    DigestValue,
    PositiveIdentifier,
    StageContentRequest,
    StageContentResponse,
    _ContractModel,
    _VersionedContractModel,
)

VoiceVersion = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ProjectsRequest(_VersionedContractModel):
    pass


class Project(_ContractModel):
    id: PositiveIdentifier
    name: str


class Projects(_VersionedContractModel):
    projects: list[Project]


class ProjectRequest(_VersionedContractModel):
    topic_id: PositiveIdentifier


class UploadedArticleImage(_VersionedContractModel):
    attachment_id: PositiveIdentifier


class ContextRequest(ProjectRequest):
    voice_version: VoiceVersion | None = None


class ManuscriptRequest(ProjectRequest):
    title: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1, max_length=MAX_STAGE_BODY_BYTES)
    content_type: Literal["long_article", "image_text"] = "long_article"

    @field_validator("body")
    @classmethod
    def nonempty_full_text(cls, value):
        if not value.strip() or len(value.encode("utf-8")) > MAX_STAGE_BODY_BYTES:
            raise ValueError("A nonempty full manuscript within the staging limit is required")
        return value

    def as_stage_request(self):
        return StageContentRequest.model_validate(self.model_dump())


class VoiceInfo(_ContractModel):
    version: str
    name: str


class WritingContext(_VersionedContractModel):
    project: Project
    audience: str
    columns: list[str]
    instructions: str
    roles: str
    default_voice: str | None
    voices: list[VoiceInfo]
    selected_voice: str | None
    voice_rules: str


class ListDraftsRequest(ProjectRequest):
    title: str = Field(default="", max_length=256)
    date_from: date | None = None
    date_to: date | None = None
    before_id: PositiveIdentifier | None = None
    limit: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not exceed date_to")
        return self


class DraftSummary(_ContractModel):
    id: PositiveIdentifier
    title: str
    created_at: datetime
    base_version: datetime


class DraftPage(_VersionedContractModel):
    timezone: str
    drafts: list[DraftSummary]
    next_before_id: int | None


class DraftRequest(ProjectRequest):
    article_id: PositiveIdentifier


class Paragraph(_ContractModel):
    paragraph: int
    text: str


class DraftDetail(_VersionedContractModel):
    draft: DraftSummary
    topic_id: int
    body: str
    paragraphs: list[Paragraph]
    edit_url: str
    content_digest: DigestValue | None = None


class ParagraphChange(_ContractModel):
    paragraph: int = Field(gt=0)
    replacement: str = Field(max_length=MAX_STAGE_BODY_BYTES)


class RevisionRequest(DraftRequest):
    base_version: datetime
    voice_version: VoiceVersion | None = None
    changes: list[ParagraphChange] = Field(min_length=1, max_length=512)


class RevisionResponse(_VersionedContractModel):
    article_id: int
    base_version: datetime
    diff: list[str]
    edit_url: str


Instruction = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class GenerateDraftRequest(ContextRequest):
    instructions: Instruction
    material: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80000)]


class OptimizeDraftRequest(DraftRequest):
    base_version: datetime
    voice_version: VoiceVersion | None = None
    instructions: Instruction


class SuggestedChanges(_ContractModel):
    changes: list[ParagraphChange] = Field(min_length=1, max_length=512)


class CreatedDraft(StageContentResponse):
    edit_url: str


class ArticleFileImage(_ContractModel):
    path: str = Field(min_length=1, max_length=1024,
                      description="Local image destination as it appears in the manuscript, decoded.")
    attachment_id: PositiveIdentifier


class ArticleFileRequest(ProjectRequest):
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    text: str = Field(min_length=1, max_length=MAX_STAGE_BODY_BYTES,
                      description="Complete text of the article supplied by the author, with paragraphs and Markdown intact.")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)] | None = None
    # Empty imports retain the payload digest of pre-image clients and stored operations.
    images: list[ArticleFileImage] = Field(default_factory=list, max_length=MAX_ARTICLE_IMAGES,
                                           exclude_if=lambda images: not images)

    @field_validator("filename")
    @classmethod
    def basename_only(cls, value):
        if PureWindowsPath(value).name != value or value in {".", ".."} or any(ord(c) < 32 for c in value):
            raise ValueError("请提供文章文件名")
        return value

    @field_validator("text")
    @classmethod
    def complete_text(cls, value):
        if not value.strip() or "\0" in value or len(value.encode("utf-8")) > MAX_STAGE_BODY_BYTES:
            raise ValueError("请提供 1 MiB 以内的可读正文")
        return value


class WechatAccount(_ContractModel):
    account_id: PositiveIdentifier
    name: str
    available: bool
    detail: str


class WechatAccounts(_VersionedContractModel):
    accounts: list[WechatAccount]


class PublishWechatRequest(DraftRequest):
    account_id: PositiveIdentifier
    expected_content_digest: DigestValue


class PublicationLookup(ProjectRequest):
    job_id: PositiveIdentifier


class WechatPublication(_VersionedContractModel):
    article_id: PositiveIdentifier
    account_id: PositiveIdentifier
    job_id: PositiveIdentifier
    status: str
    visibility: str
    public_url: str | None
    detail: str | None


def editor_path(article_id):
    return f"/admin/#/articles/{article_id}"
