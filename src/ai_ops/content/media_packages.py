"""Offline production files for blog, podcast and video editions of a confirmed manuscript."""

import json

from ..core.models import Article, ArticleEditorial
from ..core.schemas import PodcastBrief, VideoBrief
from .manuscript import numbered_paragraphs

MEDIA_TYPES = {"video": "video", "podcast": "audio", "blog": "long_article"}
SOURCE_ASSETS = {
    "video": {"image", "video", "audio"},
    "podcast": {"image", "audio"},
    "blog": {"image"},
}
BILIBILI_FILES = {("video", "render"): "video.mp4", ("image", "cover"): "cover.jpg"}


def bilibili_article_fields(script):
    """Shared fields for a workbench production and scripts/bili_pack.py stage."""
    return {
        "title": script["title"],
        "body": script["desc"],
        "content_type": "video",
        "target_platforms": ["bilibili"],
        "extra": {"tags": script["tags"], "bilibili_tid": int(script["tid"])},
    }


def export_asset_names(db, article):
    row = db.get(ArticleEditorial, article.id)
    state = row.record if row else {}
    if not (
        state.get("rendered_from")
        and state.get("media_kind") == "video"
        and state.get("production", {}).get("submission")
    ):
        return {}
    names = {}
    for asset in article.assets:
        filename = BILIBILI_FILES.get((asset.asset_type, (asset.meta or {}).get("role")))
        if filename:
            names[asset.id] = filename
    return names


def write_media_files(bundle, db, article):
    row = db.get(ArticleEditorial, article.id)
    state = row.record if row else {}
    medium = state.get("media_kind")
    if medium not in MEDIA_TYPES:
        return
    origin = state["parent"]
    parent = db.get(Article, origin["id"])
    metadata = db.get(ArticleEditorial, origin["id"])
    revision = metadata.record.get("revisions", {}).get(origin["revision"]) if metadata else None
    if not parent or parent.topic_id != article.topic_id or not revision:
        raise ValueError("找不到该项目的来源定稿")
    parent_link = f"/admin/#/articles/{parent.id}?topic={parent.topic_id}"
    production = state.get("production", {})
    body = production.get("script", article.body)
    paragraphs = list(numbered_paragraphs(body).values())
    bundle.writestr("来源定稿.md", f"# {revision['title']}\n\n{revision['body']}\n")
    bundle.writestr(
        "manifest.json",
        json.dumps(
            {
                "schema_version": 1,
                "medium": medium,
                "project_id": article.topic_id,
                "edition_id": article.id,
                "source_article_id": parent.id,
                "source_revision": origin["revision"],
                "source_voice": origin.get("voice"),
                "source_edit_path": parent_link,
                "assets": state["media_assets"],
                **(
                    {"production": state["production"], "source_edition_id": state["rendered_from"]}
                    if state.get("rendered_from")
                    else {}
                ),
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    if medium == "video":
        if submission := production.get("submission"):
            # This pack is directly readable by the existing Bilibili pack/stage CLI.
            submission = {**submission, "title": article.title, "desc": article.body,
                          "tags": (article.extra or {}).get("tags", submission["tags"]),
                          "tid": (article.extra or {}).get("bilibili_tid", submission["tid"])}
            script = {
                **submission,
                "cover_title": submission["title"],
                "cover_sub": "",
                "slides": [{"kicker": "", "title": submission["title"], "lines": []}],
            }
            bundle.writestr("pack.json", json.dumps(script, ensure_ascii=False, indent=2))
        scenes = []
        pictures = [a["file"] for a in state["media_assets"] if a["kind"] == "image"]
        for index, text in enumerate(paragraphs, start=1):
            if pictures:
                frame = f"使用项目配图 ![镜头 {index}]({pictures[(index - 1) % len(pictures)]})"
            else:
                # A text-card shot can be produced without external footage or generated illustrations.
                caption = text.strip().splitlines()[0][:40]
                frame = f"文字卡片\n\n> {caption}"
            scenes.append(f"## 镜头 {index}\n\n{frame}\n\n口播\n\n{text}")
        bundle.writestr("分镜与口播.md", f"# {article.title}\n\n" + "\n\n".join(scenes) + "\n")
        brief = VideoBrief(theme=article.title, script=body)
        bundle.writestr("video-brief.json", brief.model_dump_json(indent=2))
    elif medium == "podcast":
        chapters = "\n\n".join(
            f"## 第 {index} 节\n\n{text}" for index, text in enumerate(paragraphs, start=1)
        )
        bundle.writestr("播客录制稿.md", f"# {article.title}\n\n{chapters}\n")
        brief = PodcastBrief(query=f"{article.title}\n\n{body}")
        bundle.writestr("podcast-brief.json", brief.model_dump_json(indent=2))
    else:
        # JSON strings are valid quoted YAML scalars, including multiline/punctuation in titles.
        title = json.dumps(article.title, ensure_ascii=False)
        pictures = [
            f"![配图 {index}]({asset['file']})"
            for index, asset in enumerate(state["media_assets"], start=1)
        ]
        gallery = "\n\n".join(pictures)
        bundle.writestr(
            "post.md",
            f"---\ntitle: {title}\n---\n\n{body}\n" + (f"\n{gallery}\n" if gallery else ""),
        )
    return medium
