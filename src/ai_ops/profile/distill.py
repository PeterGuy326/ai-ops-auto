"""Deterministic, local weekly profile measurements with source evidence."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median

from ..news.style import MODES
from ..personal_im.store import Store, timestamp
from .library import records, summary

_SENTENCES = re.compile(r"[^。！？!?\n]+[。！？!?]*")
_WORDS = ("其实", "我想", "比如", "你看", "所以", "先", "然后", "不过", "收到", "可以")
_PURPOSES = {
    "拒绝": ("抱歉", "不能", "不方便", "没办法", "暂时不"),
    "催办": ("请问", "进度", "尽快", "提醒", "何时", "什么时候"),
    "同意": ("收到", "没问题", "同意", "好的", "可以"),
}
_PUNCTUATION = "，。！!?？、…：:；;,.～"
_DEFAULT_DAYS = 7


def window(since: datetime | None, until: datetime | None) -> tuple[str, str]:
    end = until or datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start = since or end - timedelta(days=_DEFAULT_DAYS)
    first, last = timestamp(start), timestamp(end)
    if first >= last:
        raise ValueError("the start of the profile window must precede its end")
    return first, last


def ranked(values: Counter, limit: int = 15) -> dict:
    return dict(sorted(values.items(), key=lambda item: (-item[1], item[0]))[:limit])


def voice(corpus: list[dict]) -> dict:
    lengths = []
    openings: Counter = Counter()
    punctuation: Counter = Counter()
    words: Counter = Counter()
    purposes: dict[str, Counter] = defaultdict(Counter)
    for row in corpus:
        raw = re.sub(r"https?://\S+", " ", row["text"])
        first = ""
        for match in _SENTENCES.finditer(raw):
            phrase = match.group().strip()
            if phrase:
                lengths.append(len(phrase))
                first = first or phrase
        if not first:
            continue
        start = next((w for w in _WORDS if first.startswith(w)), None)
        openings[start or ("问句" if first.endswith(("？", "?")) else "陈述")] += 1
        punctuation.update(c for c in raw if c in _PUNCTUATION)
        words.update(w for w in _WORDS if w in raw)
        for intent, markers in _PURPOSES.items():
            purposes[intent].update(w for w in markers if w in raw)

    typical = round(median(lengths)) if lengths else None
    common = ranked(Counter({word: count for word, count in words.items() if count >= 2}))
    intent_markers = {intent: ranked(counts) for intent, counts in purposes.items() if counts}
    rules = ""
    if typical is not None:
        rules = f"按作者样本的节奏写，每句中位长度为 {typical} 字。"
        if common:
            rules += "语境合适时使用" + "、".join(common) + "。"
    return {
        "name": "彼得仔 · 周语气画像",
        "source": "作者主动发送文本、本人笔记和明确标记的本人评论",
        "modes": {mode: instructions + rules for mode, instructions in MODES.items()},
        "metrics": {
            "messages": len(corpus), "sentences": len(lengths), "median_chars": typical,
            "sentence_length_buckets": dict(Counter(
                "1–10" if n <= 10 else "11–20" if n <= 20 else "21–40" if n <= 40 else "41+"
                for n in lengths
            )),
            "openings": ranked(openings), "punctuation": ranked(punctuation),
            "recurring_words": common, "intent_markers": intent_markers,
        },
        "evidence": [{"id": item["id"], "source": item["channel"]} for item in corpus],
    }


def taste(library: list[dict]) -> tuple[list[dict], dict]:
    by_author = defaultdict(list)
    topics: Counter = Counter()
    for item in library:
        data = item["details"]
        topics.update(set(data.get("topics") or ()))
        author = data.get("author")
        if author:
            by_author[(data["platform"], author)].append(item)

    profiles = []
    for (platform, author), items in sorted(by_author.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        opening: Counter = Counter()
        actions: Counter = Counter()
        paragraphs = []
        images = []
        cover_count = 0
        headings = []
        for row in items:
            data = row["details"]
            structure = data.get("structure", {})
            if structure.get("opening_style"):
                opening[structure["opening_style"]] += 1
            paragraphs.extend(structure.get("paragraph_lengths") or [])
            if "headings" in structure:
                headings.append(len(structure["headings"]))
            if "image_count" in data:
                images.append(data["image_count"])
            cover_count += bool(data.get("has_cover"))
            actions[data["action_label"]] += 1
        signals = {
            "patterns": ranked(opening), "median_paragraph_length": median(paragraphs) if paragraphs else None,
            "median_heading_count": median(headings) if headings else None,
            "median_image_count": median(images) if images else None,
            "with_cover": cover_count, "actions": ranked(actions),
        }
        examples = []
        for label, value in (
            ("常见开篇", "、".join(signals["patterns"])),
            ("段落字数中位数", signals["median_paragraph_length"]),
            ("小标题数中位数", signals["median_heading_count"]),
            ("图片数中位数", signals["median_image_count"]),
            ("带封面样本数", signals["with_cover"] if images else None),
        ):
            if value not in (None, ""):
                examples.append(f"{label}为{value}。")
        profiles.append({
            "name": f"{author} · 收藏偏好", "source": f"{platform} 上的授权收藏记录",
            "author": author, "platform": platform, "count": len(items), "metrics": signals,
            "modes": {mode: instructions + "".join(examples) for mode, instructions in MODES.items()},
            "evidence": [{"id": item["id"], "source": item["source"], "url": item["details"].get("url")}
                         for item in items],
        })
    priority = {
        "topics": [{"name": topic, "count": count} for topic, count in ranked(topics).items()],
        "basis": "收藏标签和 GitHub 主题的出现次数",
    }
    return profiles, priority


def distill(store: Store, since: str, until: str) -> dict:
    libraries, errors = records(store, since, until)
    by_author, directions = taste(libraries["taste"])
    return {
        "window": {"since": since, "until": until},
        "libraries": summary(libraries), "source_errors": errors,
        "voice": voice(libraries["corpus"]), "taste": by_author, "directions": directions,
    }


def digest(value: dict) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(data).hexdigest()[:20]
