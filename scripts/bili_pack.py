#!/usr/bin/env python
"""Build a Bilibili submission pack from one JSON script: video, cover, copy list.

The video is a silent card-tap piece: one card per slide, text fading and
pushing in, cards cross-fading into each other. It needs only ffmpeg (libass
for the text, libx264 and aac for the output), no model key and no network.

    python scripts/bili_pack.py build --script pack.json --out DIR

``pack.json``::

    {
      "title": "...", "desc": "...", "tags": ["..."],
      "cover_title": "...", "cover_sub": "...", "tid": 122,
      "slides": [{"kicker": "...", "title": "...", "lines": ["...", "..."]}]
    }

Nothing here uploads. The pack is for a person to submit by hand.

Exit codes: 0 = built, 1 = a limit was exceeded or the build failed,
2 = usage problem.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

WIDTH, HEIGHT, FPS = 1080, 1920, 30
SECONDS_PER_SLIDE = 5.0  # one time slot per card, start to start
FADE_MS = 350  # fade-in at the start of a card and fade-out at its end
# Cards never overlap. Two half-transparent pages of text stacked on each
# other read as a double image, so a card is fully gone before the next begins.
SAFE_BOTTOM = 300  # Bilibili overlays the bottom of a vertical video in the app

TITLE_FONT, BODY_FONT = "Noto Sans SC", "Noto Sans SC"
TITLE_MAX, DESC_MAX, TAGS_MAX = 80, 250, 200  # official limits, exclusive
LINE_MAX_UNITS = 34  # half-width units that fit one body line at BODY_SIZE

BG_TOP, BG_BOTTOM = (0x14, 0x1C, 0x2E), (0x24, 0x36, 0x54)
ACCENT = (0x5B, 0xC8, 0xF5)


def units(text: str) -> int:
    """Width in half-width units: a CJK character counts 2."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def ass_time(seconds: float) -> str:
    """``H:MM:SS.cc`` — libass reads exactly two fractional digits."""
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_color(rgb: tuple[int, int, int], alpha: int = 0) -> str:
    """ASS colours are &HAABBGGRR."""
    r, g, b = rgb
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def escape(text: str) -> str:
    """Braces and backslashes are ASS markup; a newline becomes a line break."""
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def build_ass(slides: list[dict], total: float) -> str:
    """One dialogue event per text run; each card fades and pushes in."""
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Kicker,{BODY_FONT},44,{ass_color(ACCENT)},&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,6,0,1,0,0,5,90,90,0,1
Style: Title,{TITLE_FONT},104,{ass_color((255, 255, 255))},&H000000FF,{ass_color(BG_BOTTOM)},&H00000000,1,0,0,0,100,100,2,0,1,5,2,5,90,90,0,1
Style: Body,{BODY_FONT},64,{ass_color((0xE6, 0xEA, 0xF2))},&H000000FF,{ass_color(BG_BOTTOM)},&H00000000,0,0,0,0,100,100,1,0,1,3,1,5,130,130,0,1
Style: Page,{BODY_FONT},40,{ass_color((0x8A, 0x9A, 0xB8))},&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,2,0,1,0,0,7,90,90,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for index, slide in enumerate(slides):
        start = index * SECONDS_PER_SLIDE
        head_t, tail_t = ass_time(start), ass_time(min(start + SECONDS_PER_SLIDE, total))
        # Every run of a card repeats the same move and fade, so the card
        # rises and fades as one unit. The page number is the only thing that
        # does not move; it fades in place with its card.
        motion = rf"\move(0,18,0,0,0,{int(SECONDS_PER_SLIDE * 1000)})\fad({FADE_MS},{FADE_MS})"
        top = HEIGHT // 2 - 430
        runs = [
            ("Kicker", rf"\an7\pos(90,{top})", escape(slide["kicker"])),
            ("Title", rf"\an7\pos(90,{top + 80})", escape(slide["title"])),
        ]
        y = top + 240
        for line in slide["lines"]:
            runs.append(("Body", rf"\an7\pos(130,{y})", escape(line)))
            y += 112
        for style, position, text in runs:
            events.append(f"Dialogue: 1,{head_t},{tail_t},{style},,0,0,0,,{{{position}{motion}}}{text}")
        events.append(
            f"Dialogue: 2,{head_t},{tail_t},Page,,0,0,0,,"
            f"{{\\an8\\pos({WIDTH // 2},{150})\\fad(350,350)}}{index + 1} / {len(slides)}"
        )
    return head + "\n".join(events) + "\n"


def find_ffmpeg() -> str:
    """The project's convention is the static build in ~/.local/bin; PATH is the fallback."""
    local = Path.home() / ".local" / "bin" / "ffmpeg"
    if local.is_file() and os.access(local, os.X_OK):
        return str(local)
    found = shutil.which("ffmpeg")
    if found is None:
        raise RuntimeError("找不到 ffmpeg：需要 ~/.local/bin/ffmpeg 或 PATH 上的 ffmpeg（须含 libass、libx264）")
    return found


def run(ffmpeg: str, args: list[str]) -> None:
    """Run ffmpeg, and on failure show its last lines without ever echoing a command line."""
    proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", *args],
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg 失败：" + (proc.stderr.strip().splitlines() or ["（无输出）"])[-1][:300])


def check_limits(script: dict) -> list[str]:
    """Every official Bilibili limit, so a pack is never built that cannot be submitted."""
    tags = ",".join(script["tags"])
    problems: list[str] = []
    if not isinstance(script["title"], str) or not script["title"].strip():
        problems.append("标题不能为空")
    if len(script["title"]) >= TITLE_MAX:
        problems.append(f"标题 {len(script['title'])} 字，须少于 {TITLE_MAX}")
    if len(script["desc"]) >= DESC_MAX:
        problems.append(f"简介 {len(script['desc'])} 字，须少于 {DESC_MAX}")
    if not script["tags"]:
        problems.append("至少一个标签")
    if len(tags) >= TAGS_MAX:
        problems.append(f"标签合计 {len(tags)} 字，须少于 {TAGS_MAX}")
    for index, slide in enumerate(script["slides"], 1):
        if not slide["title"].strip():
            problems.append(f"第 {index} 页没有标题")
        for line in slide["lines"]:
            if units(line) > LINE_MAX_UNITS:
                problems.append(f"第 {index} 页这行太长（{units(line)}，上限 {LINE_MAX_UNITS}）：{line}")
    return problems


def build_cover(ffmpeg: str, script: dict, out: Path) -> None:
    """A single still frame with the cover text; the same fonts and palette as the video."""
    ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cover,{TITLE_FONT},150,{ass_color((255, 255, 255))},&H000000FF,{ass_color(BG_BOTTOM)},&H00000000,1,0,0,0,100,100,4,0,1,8,4,5,80,80,0,1
Style: Sub,{BODY_FONT},56,{ass_color(ACCENT)},&H000000FF,{ass_color(BG_BOTTOM)},&H00000000,1,0,0,0,100,100,4,0,1,4,2,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,Cover,,0,0,0,,{{\\an5\\pos({WIDTH // 2},{HEIGHT // 2 - 80})}}{escape(script["cover_title"])}
Dialogue: 0,0:00:00.00,0:00:05.00,Sub,,0,0,0,,{{\\an5\\pos({WIDTH // 2},{HEIGHT // 2 + 250})}}{escape(script["cover_sub"])}
"""
    ass_file = out / "cover.ass"
    ass_file.write_text(ass, encoding="utf-8")
    try:
        run(ffmpeg, [
            "-y", "-f", "lavfi", "-i", background_source(1.0),
            "-vf", f"ass={ass_path(ass_file)}", "-frames:v", "1", "-update", "1", str(out / "cover.jpg"),
        ])
    finally:
        ass_file.unlink(missing_ok=True)


def background_source(duration: float) -> str:
    """A still top-to-bottom gradient as a lavfi source.

    Two defaults of ``gradients`` make one script render differently each
    time, so both are pinned:

    * ``speed`` (0.01) rotates the gradient from a random phase, which moves
      the background behind text that does not move and costs bitrate.
    * ``seed`` (-1) is random. Even with speed=0 the mid-tone pixels shift by
      one level between runs, which changes the encoder's output and the
      cover's bytes. A fixed seed makes the whole pack reproducible.
    """
    top = f"0x{BG_TOP[0]:02X}{BG_TOP[1]:02X}{BG_TOP[2]:02X}"
    bottom = f"0x{BG_BOTTOM[0]:02X}{BG_BOTTOM[1]:02X}{BG_BOTTOM[2]:02X}"
    return (
        f"gradients=s={WIDTH}x{HEIGHT}:c0={top}:c1={bottom}"
        f":x0=0:y0=0:x1=0:y1={HEIGHT}:speed=0:seed=7:d={duration:.3f},format=yuv420p"
    )


def ass_path(path: Path) -> str:
    """A path the ass filter accepts: Windows drive colons and every special character escaped."""
    text = str(path.resolve())
    for ch in "\\:'[]":
        text = text.replace(ch, "\\" + ch)
    return text


def build_video(ffmpeg: str, script: dict, out: Path) -> float:
    """Render the silent video; returns its length in seconds."""
    slides = script["slides"]
    total = len(slides) * SECONDS_PER_SLIDE
    ass_file = out / "cards.ass"
    ass_file.write_text(build_ass(slides, total), encoding="utf-8")
    try:
        # ffmpeg options are positional: every input comes first, then the
        # filters and encoders, then the one output. An input placed after an
        # output option makes ffmpeg apply that option to the input instead.
        run(ffmpeg, [
            "-y",
            # A silent AAC track: some uploaders reject a file with no audio stream.
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-f", "lavfi", "-i", background_source(total),
            "-map", "1:v", "-map", "0:a",
            "-vf", f"ass={ass_path(ass_file)}",
            "-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            # Bilibili recommends a keyframe at least every 10 seconds.
            "-g", str(FPS * 2), "-movflags", "+faststart",
            "-t", f"{total:.3f}",  # anullsrc never ends on its own; cut both at the video's length
            "-c:a", "aac", "-b:a", "128k",
            str(out / "video.mp4"),
        ])
    finally:
        ass_file.unlink(missing_ok=True)
    return total


def write_copy_list(script: dict, total: float, out: Path) -> None:
    """One file with everything to paste into the submission form, in form order."""
    zones = {
        1: "动画", 3: "音乐", 4: "游戏", 5: "娱乐", 11: "电视剧", 13: "番剧", 21: "日常",
        23: "电影", 36: "知识", 76: "美食", 119: "鬼畜", 122: "野生技术协会", 124: "社科·法律·心理",
        136: "音游", 155: "时尚", 160: "生活", 188: "科普", 207: "财经商业", 217: "动物圈",
        223: "汽车", 234: "运动", 250: "出行", 251: "三农", 258: "影视杂谈", 263: "MV",
    }
    tid = int(script["tid"])
    tid_name = script.get("tid_name") or zones.get(tid, "（请在投稿页的分区列表里核对）")
    lines = [
        "# B 站投稿清单",
        "",
        "按投稿页从上到下的顺序，逐项复制粘贴。",
        "",
        "## 1. 上传文件",
        "",
        "- 视频：video.mp4",
        "- 封面：cover.jpg（封面是选填项；要传就在「选择封面」里上传它）",
        "",
        "## 2. 标题",
        "",
        script["title"],
        "",
        "## 3. 分区",
        "",
        f"投稿页里选：{tid_name}",
        f"（分区 id {tid}；页面没有这一项就选最接近的，不影响发布）",
        "",
        "## 4. 简介",
        "",
        script["desc"],
        "",
        "## 5. 标签",
        "",
        "每个标签单独输入一个，输入框里打一个按一次回车：",
        "",
        *[f"- {tag}" for tag in script["tags"]],
        "",
        f"合计 {len(','.join(script['tags']))} 字（上限 200）",
        "",
        "## 6. 投稿前核对",
        "",
        "- [ ] 类型选「自制」",
        f"- [ ] 视频时长显示约 {total:.0f} 秒",
        "- [ ] 标题、简介、标签与上面一致",
        "- [ ] 封面已上传（如果要用）",
        "",
        f"成片信息：{WIDTH}×{HEIGHT} 竖屏，{FPS} fps，H.264 + 静音 AAC 音轨，无背景音乐。",
    ]
    (out / "投稿清单.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="bili_pack.py",
        description="从一份 JSON 脚本生成 B 站投稿包：视频、封面、投稿清单。不上传。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="生成投稿包")
    build.add_argument("--script", required=True, help="脚本 JSON")
    build.add_argument("--out", required=True, help="输出目录（会写入 video.mp4 / cover.jpg / 投稿清单.md）")
    check = commands.add_parser("check", help="只校验长度限制，不生成任何文件")
    check.add_argument("--script", required=True, help="脚本 JSON")
    stage = commands.add_parser("stage", help="把已生成的投稿包存为工作台草稿")
    stage.add_argument("--script", required=True, help="该投稿包使用的脚本 JSON")
    stage.add_argument("--out", required=True, help="含 video.mp4 与 cover.jpg 的素材导入目录")
    stage.add_argument("--topic", required=True, type=int, help="工作台专题 ID")
    return parser.parse_args(argv)


def stage_pack(script, out, topic):
    from ai_ops.agent_contract.client import AgentContractClient, DEFAULT_AGENT_API_URL
    from ai_ops.agent_contract.digest import canonical_sha256
    from ai_ops.agent_contract.schemas import StageContentRequest

    assets, hashes = [], []
    for filename, kind in (("video.mp4", "video"), ("cover.jpg", "image")):
        path = out / filename
        with path.open("rb") as stream:
            if path.stat().st_size == 0:
                raise ValueError(f"{filename} 是空文件")
            hashes.append(hashlib.file_digest(stream, "sha256").hexdigest())
        assets.append({"asset_type": kind, "source": "external_tool", "local_path": str(path),
                       "meta": {"role": "cover" if kind == "image" else "video"}})
    request = StageContentRequest(topic_id=topic, title=script["title"], body=script["desc"], content_type="video",
                                  target_platforms=["bilibili"], assets=assets,
                                  extra={"tags": script["tags"], "bilibili_tid": int(script["tid"])})
    key = canonical_sha256({"request": request.model_dump(mode="json"), "files": hashes})
    with AgentContractClient(base_url=os.environ.get("AI_OPS_URL", DEFAULT_AGENT_API_URL),
                             token=os.environ.get("AI_OPS_TOKEN", "")) as client:
        return client.stage_content(request, "bili-pack-" + key)


def load_script(path: str) -> dict:
    try:
        script = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"读不了脚本 {path}：{exc.__class__.__name__}") from exc
    required = ("title", "desc", "tags", "cover_title", "cover_sub", "tid", "slides")
    missing = [key for key in required if key not in script]
    if missing:
        raise RuntimeError(f"脚本缺少字段：{', '.join(missing)}")
    if not isinstance(script["slides"], list) or not script["slides"]:
        raise RuntimeError("slides 至少要有一页")
    for index, slide in enumerate(script["slides"], 1):
        for key in ("kicker", "title", "lines"):
            if key not in slide:
                raise RuntimeError(f"第 {index} 页缺少字段 {key}")
    return script


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        script = load_script(args.script)
    except RuntimeError as exc:
        print(f"  ✗ {exc}", file=sys.stderr)
        return 2
    problems = check_limits(script)
    if problems:
        print("  ✗ 超出 B 站的限制，没有生成：", file=sys.stderr)
        for problem in problems:
            print(f"    - {problem}", file=sys.stderr)
        return 1
    if args.command == "check":
        print("  ✓ 标题、简介、标签和每页文字都在限制内")
        return 0
    out = Path(args.out).expanduser().resolve()
    if args.command == "stage":
        try:
            result = stage_pack(script, out, args.topic)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"投稿包入库失败：{exc}", file=sys.stderr)
            return 1
        print(f"工作台草稿 #{result.content_id}，内容摘要 {result.content_digest}")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    try:
        ffmpeg = find_ffmpeg()
        total = build_video(ffmpeg, script, out)
        build_cover(ffmpeg, script, out)
    except RuntimeError as exc:
        print(f"  ✗ {exc}", file=sys.stderr)
        return 1
    write_copy_list(script, total, out)
    print(f"  ✓ 投稿包已生成：{out}")
    print(f"    video.mp4  {total:.1f} 秒，{len(script['slides'])} 页")
    print("    cover.jpg")
    print("    投稿清单.md  ← 打开它，按顺序复制粘贴")
    return 0


if __name__ == "__main__":
    sys.exit(main())
