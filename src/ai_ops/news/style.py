"""Named, versioned editorial profiles derived locally from confirmed speaker turns."""

from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

MODES = {
    "brief": "快讯。首段交代谁、何时、做了什么，每张图只解释一个变化。",
    "analysis": "解读。从读者的问题切入，用公告里的具体证据回答，再讲尚待观察的事。",
    "spoken": "口播。短句，一口气只讲一件事，换镜头时用自然的承接句。",
}
GENERIC = {"name": "通用科技编辑", "version": "generic-v1", "modes": MODES}


def written_voice_rules(articles: list[str]) -> str:
    """Measure recurring traits across complete works without sending them to a provider."""
    sentences, lengths, starts, ends = [], [], [], []
    uses = Counter()
    markers = ("我发现", "我想", "其实", "比如", "例如", "换句话说", "具体来说", "也就是说",
               "因为", "所以", "但是", "不过", "首先", "后来", "最后", "你看")
    for body in articles:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        lengths.extend(len(re.sub(r"\s+", "", p)) for p in paragraphs)
        phrases = [m.group().strip() for m in re.finditer(r"[^。！？!?\n]+[。！？!?]*", body) if m.group().strip()]
        sentences.extend(map(len, phrases))
        starts.append(phrases[0][:60] if phrases else paragraphs[0][:60])
        ends.append(phrases[-1][-60:] if phrases else paragraphs[-1][-60:])
        words = {w for w in markers if w in body}
        words.update(re.findall(r"\b[A-Za-z][A-Za-z-]{2,}\b", body.casefold()))
        words.update(p for p in re.split(r"[，,；;：:。！？!?\s]+", body) if 2 <= len(p) <= 8)
        uses.update(words)
    repeated = [f"“{word}”（{n} 篇）" for word, n in sorted(uses.items(), key=lambda item: (-item[1], item[0]))
                if n >= 2][:8]
    return "\n".join((
        "常用表达：" + ("、".join(repeated) if repeated else "样本之间未观察到重复的独立短语。"),
        f"句段节奏：每句中位长度约 {round(statistics.median(sentences)) if sentences else 0} 字，"
        f"每段中位长度约 {round(statistics.median(lengths))} 字。",
        f"开头：{sum(s.endswith(('？', '?')) for s in starts)}/{len(starts)} 篇从问题切入。参考开篇：“{starts[0]}”",
        f"结尾：{sum(s.endswith(('？', '?')) for s in ends)}/{len(ends)} 篇以问题收尾。参考收束：“{ends[-1]}”",
    ))


def read_style(path: Path | None) -> dict:
    if path is None:
        path = Path(__file__).resolve().parents[3] / "docs/styles/fengji-v1.json"
        if not path.is_file():
            path = Path(sys.prefix) / "share/ai-ops-auto/docs/styles/fengji-v1.json"
    profile = json.loads(path.read_text(encoding="utf-8"))
    if (
        not profile.get("version")
        or not profile.get("name")
        or not all(isinstance(profile.get("modes", {}).get(k), str) for k in MODES)
    ):
        raise ValueError("风格文件缺少版本、名称或三套写作规则")
    return profile


def minutes(command: str, meeting: str, profile: str, cursor: str = "") -> dict:
    cmd = ["dws", "minutes", "get", command, "--id", meeting, "--format", "json"]
    if profile:
        cmd += ["--profile", profile]
    if cursor:
        cmd += ["--cursor", cursor]
    response = subprocess.run(cmd, capture_output=True, timeout=70)
    if response.returncode:
        raise RuntimeError(f"dws {command} 读取失败 (exit={response.returncode})")
    data = json.loads(response.stdout)
    if not data.get("success"):
        raise RuntimeError(f"dws {command} 返回失败")
    return data["result"]


def learn_style(meeting: str, speaker: str, name: str, profile: str, directory: Path) -> Path:
    minutes("summary", meeting, profile)
    cursor, seen, samples = "", set(), []
    while True:
        page = minutes("transcription", meeting, profile, cursor)
        for p in page["paragraphList"]:
            label = p.get("nickName") or (p.get("speakerDisplay") or {}).get("nickName")
            if label == speaker and isinstance(p.get("paragraph"), str) and p["paragraph"].strip():
                samples.append(p["paragraph"].strip())
        if not page.get("hasNext"):
            break
        cursor = page.get("nextToken")
        if not cursor or cursor in seen:
            raise ValueError("听记分页未完整返回")
        seen.add(cursor)
    sentences = [s.strip() for t in samples for s in re.split(r"[。！？!?\n]+", t) if s.strip()]
    if len(sentences) < 5:
        raise ValueError("该发言标签有效句少于 5，暂不足以提取风格")
    median = round(statistics.median(map(len, sentences)))
    words = ("比如", "举个例子", "所以", "其实", "具体来说", "首先", "接下来", "你看", "然后")
    corpus = " ".join(sentences)
    counts = {w: corpus.count(w) for w in words if corpus.count(w) >= 2}
    frequent = sorted(counts, key=counts.get, reverse=True)[:3]
    rule = f"原始口语每句中位长度约 {median} 字，书面稿按意思拆句。"
    if frequent:
        rule += f"语意合适时可用{'、'.join(frequent)}串起观点。"
    # Persist only aggregate evidence. Raw transcript and meeting content stay out of model requests.
    result = {
        "name": name,
        "turns": len(samples),
        "sentences": len(sentences),
        "median_chars": median,
        "connectives": counts,
        "speaker": speaker,
        "sample_digest": hashlib.sha256(corpus.encode()).hexdigest(),
        "meeting": meeting,
        "modes": {k: rule + v for k, v in MODES.items()},
    }
    result["version"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / f"{result['version']}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return path
