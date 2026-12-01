"""Project writing samples, Codex blind comparisons and author-reviewed editing evidence."""

import os
from difflib import unified_diff
from pathlib import Path
import secrets
import stat
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..content.codex_voice import CodexVoiceDriver
from ..content.manuscript import FACT_PATTERN
from ..content.voice_learning import learn_from_finals
from ..core.models import DismissedVoiceRule, WritingVoice, WritingVoiceTrial
from ..news.editorial import structured
from ..news.writing_samples import describe_text
from . import personal_editorial as edit
from .auth import require_api_key, require_loopback_browser
from .personal_editorial import DB, Sample, Source, Text, Version

router = APIRouter(
    prefix="/topics/{topic_id}/voice-studio", dependencies=[Depends(require_api_key)]
)
TEXT_FORMATS = {".md", ".markdown", ".txt"}
MAX_BYTES = 1024 * 1024


class LocalPath(BaseModel):
    path: Text


@router.post("/local-files", dependencies=[Depends(require_loopback_browser)])
def local_files(topic_id: int, data: LocalPath, db: DB):
    edit.project(db, topic_id)
    path = Path(data.path.strip('"'))
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise HTTPException(422, "请输入本机文件或目录的绝对路径")
    if not path.exists():
        raise HTTPException(422, "找不到该路径，请检查文件名或目录")
    selected = []
    issues = []
    total = 0

    def scan_file(file, name):
        nonlocal total
        if file.is_symlink() or not file.is_file() or file.suffix.lower() not in TEXT_FORMATS:
            issues.append(f"{name}：仅支持普通 Markdown / TXT 文件")
            return
        try:
            with file.open("rb") as stream:
                raw = stream.read(MAX_BYTES - total + 1)
            if total + len(raw) > MAX_BYTES:
                issues.append(f"{name}：超过本次 1 MiB 读取上限")
                return
            body = raw.decode("utf-8-sig").strip()
            describe_text(name, body)
        except (UnicodeError, ValueError, OSError):
            issues.append(f"{name}：无法读取、正文为空或编码不是 UTF-8")
            return
        total += len(raw)
        selected.append({"name": name, "body": body})

    if path.is_dir():
        if path.is_symlink() or path == Path(path.anchor):
            raise HTTPException(422, "请选择具体的作品目录")

        def failed(err):
            issues.append(f"{Path(err.filename).name}：目录无法读取")

        visited = 0
        for root, dirs, files in os.walk(path, onerror=failed, followlinks=False):
            visited += 1
            if visited + len(issues) + len(selected) > 200:
                issues.append("目录超过本次 200 项预览上限，请选取更小的作品目录")
                break

            def traversable(name):
                child = Path(root, name)
                try:
                    flags = getattr(child.lstat(), "st_file_attributes", 0)
                except OSError as exc:
                    failed(exc)
                    return False
                return (
                    not name.startswith(".")
                    and not child.is_symlink()
                    and not flags & stat.FILE_ATTRIBUTE_REPARSE_POINT
                )

            dirs[:] = sorted(d for d in dirs if traversable(d))
            for f in sorted(files):
                if len(issues) + len(selected) >= 200:
                    issues.append("其余文件超出预览上限，请选择更小的目录")
                    break
                file = Path(root, f)
                scan_file(file, str(file.relative_to(path)))
    else:
        scan_file(path, path.name)
    return {"samples": selected, "issues": issues}


class Selection(BaseModel):
    samples: list[Sample] = Field(min_length=1, max_length=100)


class Finding(BaseModel):
    rule: Text
    file: Text
    quote: Text


class Findings(BaseModel):
    findings: list[Finding] = Field(min_length=1)


async def codex(schema, instruction, payload):
    try:
        return await structured(schema, instruction, payload, driver=CodexVoiceDriver())
    except TimeoutError:
        raise HTTPException(504, "Codex 等待模型响应超时，请稍后重试") from None
    except OSError:
        raise HTTPException(503, "无法启动或读取本机 Codex，请检查安装及目录权限") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/analyze")
async def analyze(topic_id: int, data: Selection, db: DB):
    edit.project(db, topic_id)
    if sum(len(s.body) for s in data.samples) > 240_000:
        raise HTTPException(422, "本次正文超过 24 万字符，请减少选入的作品")
    metadata, texts, seen = {}, {}, set()
    for sample in data.samples:
        source = describe_text(sample.name, sample.body)
        if source["content_sha256"] in seen:
            continue
        if sample.name in texts:
            raise HTTPException(422, "两篇作品同名但正文不同，请修改其中一个文件名以区分引用")
        seen.add(source["content_sha256"])
        metadata[sample.name] = source
        texts[sample.name] = sample.body
    result = await codex(
        Findings,
        "根据所给代表作分析开篇、论证、用词和收尾。"
        "每条规则提供一个准确的作品名和可逐字定位的原句。仅列有依据的规则。",
        texts,
    )
    rules = []
    for item in result.findings:
        if item.file not in texts or item.quote not in texts[item.file]:
            raise HTTPException(422, "Codex 引用无法在选入原文中定位，请重试")
        metadata[item.file].setdefault("examples", []).append(
            {"rule": item.rule, "quote": item.quote}
        )
        if item.rule not in rules:
            rules.append(item.rule)
    return {"rules": "\n".join(rules), "sources": list(metadata.values())}


class TrialRequest(BaseModel):
    body: Text = Field(max_length=15000)
    rules: Text = Field(max_length=30000)
    baseline: Version | None = None
    sources: list[Source] = Field(min_length=1, max_length=200)
    samples: list[Sample] = Field(default_factory=list, max_length=100)


class TrialBody(BaseModel):
    body: Text


@router.post("/trials")
async def trial(topic_id: int, data: TrialRequest, db: DB):
    edit.project(db, topic_id)
    baseline = db.get(WritingVoice, data.baseline) if data.baseline else None
    if data.baseline and (not baseline or baseline.topic_id != topic_id):
        raise HTTPException(404, "当前项目找不到选定的文风版本")
    used = {s.content_sha256 for s in data.sources}
    if baseline:
        used.update(s["content_sha256"] for s in baseline.sources)
    holdout = "".join(data.body.split())
    if (
        describe_text("试写", data.body)["content_sha256"] in used
        or any(holdout in "".join(s.body.split()) for s in data.samples)
        or any(
            holdout in "".join(example.quote.split())
            for s in data.sources
            for example in s.examples or []
        )
    ):
        raise HTTPException(422, "试写稿与代表作重合，请换一段新稿")
    variants = []
    for label, rules in [
        ("当前版" if baseline else "原稿", baseline.rules if baseline else None),
        ("候选版", data.rules),
    ]:
        body = data.body
        if rules:
            result = await codex(
                TrialBody,
                "按文风润色新稿，保持段意、事实、数字、引文和链接，"
                "只输出正文，不要标注文风版本或点评。",
                {"文风": rules, "新稿": data.body},
            )
            edit.check_facts(data.body, result.body)
            body = result.body
        variants.append(
            {
                "label": label,
                "body": body,
                "version": data.baseline if label == "当前版" else None,
                "diff": list(unified_diff(data.body.splitlines(), body.splitlines(), lineterm="")),
            }
        )
    if secrets.randbelow(2):
        variants.reverse()
    identity = uuid4().hex
    db.add(WritingVoiceTrial(id=identity, topic_id=topic_id, variants=variants))
    return {"id": identity, "bodies": [v["body"] for v in variants]}


class Pick(BaseModel):
    choice: Literal["A", "B", "neither"]


@router.post("/trials/{identity}/reveal")
def reveal(topic_id: int, identity: str, data: Pick, db: DB):
    result = db.get(WritingVoiceTrial, identity)
    if not result or result.topic_id != topic_id:
        raise HTTPException(404, "本项目没有该试写")
    db.execute(
        update(WritingVoiceTrial)
        .where(WritingVoiceTrial.id == identity, WritingVoiceTrial.choice.is_(None))
        .values(choice=data.choice)
    )
    db.refresh(result)
    if result.choice != data.choice:
        raise HTTPException(409, "这次盲选已提交，请重新试写再作选择")
    return {"choice": result.choice, "variants": result.variants}


@router.get("/edits")
def edits(topic_id: int, db: DB):
    edit.project(db, topic_id)
    return learn_from_finals(db, topic_id, FACT_PATTERN)


@router.post("/edits/{rule_id}/ignore")
def dismiss(topic_id: int, rule_id: Version, db: DB):
    edit.project(db, topic_id)
    key = (topic_id, rule_id)
    if db.get(DismissedVoiceRule, key) is None:
        try:
            with db.begin_nested():
                db.add(DismissedVoiceRule(topic_id=topic_id, rule_id=rule_id))
                db.flush()
        except IntegrityError:
            if db.get(DismissedVoiceRule, key) is None:
                raise
    return {"ignored": rule_id}
