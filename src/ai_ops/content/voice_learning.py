"""Find recurrent, attributable wording edits across different finalized manuscripts."""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from hashlib import sha256
import re

from sqlalchemy import select

from ..core.models import Article, ArticleEditorial, DismissedVoiceRule
from ..news.writing_samples import describe_text


def sentences(body):
    return [s.strip() for s in re.findall(r"[^。！？!?\n]+[。！？!?]*", body) if s.strip()]


def paired_sentences(before, after):
    left, right = sentences(before), sentences(after)
    for tag, a, b, c, d in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "replace" and b - a == d - c:
            yield from zip(left[a:b], right[c:d])


def candidate_edits(before, after):
    for tag, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        old, new = before[a:b].strip(), after[c:d].strip()
        # Only learn a local phrase change, never a replaced sentence or a masked fact.
        if "■" in old + new or max(len(old), len(new)) > 32 or (a == 0 and b == len(before)):
            continue
        if tag == "delete" and len(old) >= 2:
            yield f"删去「{old}」"
        elif tag == "insert" and len(new) >= 2:
            yield f"使用「{new}」"
        elif tag == "replace" and old and new:
            yield f"把「{old}」改为「{new}」"


def learn_from_finals(db, topic_id, fact_pattern):
    rows = db.execute(
        select(Article.id, ArticleEditorial.record)
        .join_from(Article, ArticleEditorial, ArticleEditorial.article_id == Article.id)
        .where(Article.topic_id == topic_id)
        .order_by(Article.id)
    )
    groups = defaultdict(dict)
    facts = []
    unpaired = 0
    for article_id, record in rows:
        if record.get("parent"):
            continue
        for revision, final in record.get("revisions", {}).items():
            suggestion = final.get("suggestion")
            if not suggestion or not suggestion.get("body"):
                unpaired += 1
                continue
            source = describe_text(final["title"][:256], final["body"])
            for before, after in paired_sentences(suggestion["body"], final["body"]):
                evidence = {
                    "article_id": article_id,
                    "revision": revision,
                    "title": final["title"],
                    "before": before,
                    "after": after,
                    "source": source,
                }
                if Counter(fact_pattern.findall(before)) != Counter(fact_pattern.findall(after)):
                    facts.append(evidence)
                old, new = (fact_pattern.sub("■", s) for s in (before, after))
                for edit in candidate_edits(old, new):
                    groups[edit].setdefault(article_id, evidence)
    ignored = set(
        db.scalars(
            select(DismissedVoiceRule.rule_id).where(DismissedVoiceRule.topic_id == topic_id)
        )
    )
    candidates = []
    for rule, examples in groups.items():
        identity = sha256(rule.encode()).hexdigest()
        if len(examples) >= 2 and identity not in ignored:
            candidates.append({"id": identity, "rule": rule, "examples": list(examples.values())})
    candidates.sort(key=lambda item: (-len(item["examples"]), item["rule"]))
    return {"candidates": candidates, "facts": facts, "unpaired": unpaired}
