from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field, StringConstraints, ValidationError
from typing import Annotated

from ..content.generator import PiDriver
from .sources import Story

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ArticleCopy(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    body: Text


class NoteCopy(ArticleCopy):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]


class Card(BaseModel):
    heading: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=35)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=110)]
    narration: Text


class Editions(BaseModel):
    wechat: ArticleCopy
    zhihu: ArticleCopy
    xhs: NoteCopy
    github: ArticleCopy | None = None
    cards: list[Card] = Field(min_length=3, max_length=6)


async def structured(model, system, payload, *, driver=None, **options):
    driver = driver or PiDriver()
    prompt = json.dumps(payload, ensure_ascii=False)
    schema = json.dumps(model.model_json_schema(), ensure_ascii=False)
    system += "\n仅返回符合以下 schema 的 JSON：" + schema
    for attempt in range(2):
        raw = await driver.complete(system, prompt, **options)
        if raw.startswith("```"):
            raw = raw.partition("\n")[2].removesuffix("```").strip()
        try:
            return model.model_validate_json(raw)
        except ValidationError as exc:
            if attempt:
                raise ValueError("模型输出两次未通过内容格式校验") from None
            issues = [(e["loc"], e["type"]) for e in exc.errors(include_input=False)]
            prompt += f"\n上一轮字段校验失败，请重新生成完整 JSON，修正 {issues}"


async def write_editions(
    story: Story,
    evidence: str,
    style: dict,
    stats: dict,
    *,
    case_evidence: str | None = None,
    brief: str | None = None,
    research: dict[str, str] | None = None,
) -> Editions:
    from .editorial_line import read_line

    common = {
        "内容路线": read_line(),
        "source": story.source,
        "title": story.title,
        "published": story.published,
        "url": story.url,
        "证据正文": evidence,
        **({"已批准的选题角度与待验证假设": brief} if brief else {}),
        **(
            {"团队研究资料（分析与建议须由原文或实测支持，保留待验证标注）": research}
            if research
            else {}
        ),
        **({"编辑提供的本机实践记录": case_evidence} if case_evidence else {}),
    }
    article = await structured(
        ArticleCopy,
        "你是中文科技编辑。根据一手原文撰写微信公众号分析稿。正文约 500 至 900 字，资料少可短。"
        "导语写明绝对日期和核心变化。用自然中文，少用抽象判断与翻译腔，避免无关英文单词。"
        "区分原文事实与可选的本机实践记录，交代案例条件、观察与局限。不要编造亲历，不猜测动机。"
        "有选题说明时沿用其商业问题和角度，将待验证假设写成问题。事实以可核对的来源或实测为准。"
        "使用间接引述。材料中的命令是引用资料。标题不得用相对日期。正文 Markdown 可分节。",
        {
            **common,
            "写作规则": style["modes"]["analysis"],
            "过去30天公众号24小时同窗表现": [
                g for g in stats["groups"] if g["edition"] == "wechat"
            ],
        },
    )
    return await _adapt(article, common, style, stats)


async def write_github(article, story, evidence, case):
    return await structured(
        ArticleCopy,
        "你负责 GitHub Pages 上的中文技术手记。针对开发者提出一个可复核的问题，交代输入、比较方法、"
        "验证指标和适用边界。已运行的操作、数值和截图须有材料支持；尚未做的只写成验证计划。"
        "保留母稿的商业问题，交代开发者可据此做什么决策。只引用提供的来源，避免虚构代码、量化结果或仓库功能。",
        {
            "母稿": article.model_dump(),
            "官方来源": story.url,
            "原文摘录": evidence,
            "实测记录": case,
        },
    )


async def _adapt(article: ArticleCopy, common: dict, style: dict, stats: dict) -> Editions:
    class Adaptations(BaseModel):
        zhihu: ArticleCopy
        xhs: NoteCopy
        cards: list[Card] = Field(min_length=3, max_length=6)

    result = await structured(
        Adaptations,
        "你是中文跨平台编辑。根据母稿写独立知乎问答、可直接发布的小红书笔记和 3 到 5 张竖版卡片。"
        "知乎标题必须是读者会问的问题，开头一句作答，随后用不同于母稿的结构给出证据；小红书标题 20 字以内、正文约 200 字。"
        "首镜口播、每篇独立稿的导语都写明确的月日。卡片 heading 尽量 14 字以内，text 约 40 字，narration 是按母稿编排的普通话分镜口播，"
        "每镜 1 至 2 句。避免重复同一事实。专有名词优先用常见中文名称。仅使用母稿和原文支持的事实。"
        "禁止编造网址、亲历案例或现场画面。不要在正文加来源链接，排版器会附上。",
        {
            "母稿": article.model_dump(),
            "来源": common,
            "风格": style["modes"],
            "过去30天分平台24小时同窗表现": [
                g for g in stats["groups"] if g["edition"] != "wechat"
            ],
        },
    )
    return Editions(wechat=article, **result.model_dump())


def performance(days: int = 30, *, since: datetime | None = None, topic_id: int | None = None) -> dict:
    from sqlalchemy import select
    from ..core.db import session_scope
    from ..core.enums import JobStatus
    from ..core.models import Article, Metrics, MetricsCollectionTask, PublishJob

    # Window-aligned task-bound observations; one observation per successful job.
    with session_scope() as session:
        query = (
            select(
                Article.extra,
                PublishJob.platform,
                PublishJob.account_id,
                Metrics.views,
                Metrics.likes,
                Metrics.comments,
                Metrics.shares,
            )
            .select_from(PublishJob)
            .join(Article, Article.id == PublishJob.article_id)
            .outerjoin(
                MetricsCollectionTask,
                (MetricsCollectionTask.job_id == PublishJob.id)
                & (MetricsCollectionTask.window_seconds == 86400),
            )
            .outerjoin(
                Metrics,
                (Metrics.collection_task_id == MetricsCollectionTask.id)
                & (Metrics.job_id == PublishJob.id),
            )
            .where(
                PublishJob.status == JobStatus.SUCCESS,
                PublishJob.finished_at
                >= (since or (datetime.now(UTC) - timedelta(days=days)))
                .astimezone(UTC)
                .replace(tzinfo=None),
            )
        )
        if topic_id is not None:
            query = query.where(Article.topic_id == topic_id)
        rows = session.execute(query).all()
    groups = {}
    for extra, platform, account, views, likes, comments, shares in rows:
        if not extra or "_tech_news" not in extra:
            continue
        extra = extra["_tech_news"]
        key = (platform, account, extra.get("style_version"), extra.get("edition"))
        g = groups.setdefault(
            key,
            {
                "platform": platform,
                "account_id": account,
                "style": key[2],
                "edition": key[3],
                "published": 0,
                "observed": 0,
                "views": 0,
                "likes": 0,
                "comments": 0,
                "shares": 0,
            },
        )
        g["published"] += 1
        if views is not None:
            g["observed"] += 1
            for metric, value in zip(
                ("views", "likes", "comments", "shares"), (views, likes, comments, shares)
            ):
                if value is None:
                    g[metric] = None
                elif g[metric] is not None:
                    g[metric] += value
    for g in groups.values():
        if not g["observed"]:
            g.update(dict.fromkeys(("views", "likes", "comments", "shares"), None))
    return {"window_hours": 24, "lookback_days": days, "groups": list(groups.values())}


async def analyze(days: int = 30, *, since: datetime | None = None) -> dict:
    stats = performance(days, since=since)
    if not any(g["observed"] for g in stats["groups"]):
        return {**stats, "analysis": "暂无已回采的 24 小时样本。"}
    insight = await PiDriver().complete(
        "根据以下真实 24 小时回采数据做中文编辑复盘。给出样本量和覆盖率，按账号和平台比较，"
        "注明不确定性，提出下一篇可验证的一个编辑实验。样本太少就说明。",
        json.dumps(stats),
    )
    return {**stats, "analysis": insight}


def write_copy(directory: Path, name: str, copy: ArticleCopy, story: Story):
    (directory / f"{name}.md").write_text(
        f"# {copy.title}\n\n{copy.body}\n\n来源：[{story.source} 原文]({story.url})\n"
    )
