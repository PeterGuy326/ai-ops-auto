"""``scripts/bili_pack.py``: the submission pack builder, without ffmpeg.

Each test pins something that went wrong while the first pack was built: an
ffmpeg argument in the wrong position, two cards on screen at once, a
background that changed between two builds of one script.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bili_pack.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("bili_pack_under_test", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pack = _load_script()


def test_stage_pack_posts_title_metadata_and_both_assets_once_per_version(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from ai_ops.agent_contract.client import AgentContractClient

    calls = []
    def stage(client, request, key):
        calls.append((request.model_dump(mode="json"), key))
        return SimpleNamespace(content_id=7, content_digest="a" * 64)
    monkeypatch.setattr(AgentContractClient, "stage_content", stage)
    monkeypatch.setenv("AI_OPS_TOKEN", "pack-test-token-" * 3)
    monkeypatch.setenv("AI_OPS_URL", "http://127.0.0.1:8000")
    (tmp_path / "video.mp4").write_bytes(b"test video")
    (tmp_path / "cover.jpg").write_bytes(b"test cover")
    script = _script()
    path = _write_script(tmp_path, script)
    command = ["stage", "--topic", "2", "--out", str(tmp_path), "--script", str(path)]
    assert pack.main(command) == 0 and pack.main(command) == 0
    request, key = calls[0]
    assert calls[1][1] == key and request["title"] == script["title"] and request["body"] == script["desc"]
    assert request["extra"] == {"tags": script["tags"], "bilibili_tid": script["tid"]}
    assert [a["asset_type"] for a in request["assets"]] == ["video", "image"]
    (tmp_path / "cover.jpg").write_bytes(b"changed cover")
    assert pack.main(command) == 0 and calls[2][1] != key


def _script(slides: int = 3) -> dict:
    return {
        "title": "测试标题",
        "desc": "测试简介",
        "tags": ["标签一", "标签二"],
        "cover_title": "封面\n标题",
        "cover_sub": "副标题",
        "tid": 122,
        "slides": [
            {"kicker": "小标", "title": f"第 {n} 页标题", "lines": ["第一行", "第二行", "第三行"]}
            for n in range(1, slides + 1)
        ],
    }


@pytest.fixture
def ffmpeg_calls(monkeypatch) -> list[list[str]]:
    """Replace ffmpeg with a recorder; every call's argv is appended in order."""
    calls: list[list[str]] = []
    monkeypatch.setattr(pack, "find_ffmpeg", lambda: "/fake/ffmpeg")
    monkeypatch.setattr(pack, "run", lambda ffmpeg, args: calls.append(args))
    return calls


def _write_script(tmp_path: Path, script: dict) -> Path:
    path = tmp_path / "script.json"
    path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    return path


# ------------------------------------------------------------------ the ffmpeg call


def test_both_inputs_come_before_every_output_option(ffmpeg_calls, tmp_path):
    """An input listed after an output option makes ffmpeg apply that option to the input."""
    path = _write_script(tmp_path, _script())

    assert pack.main(["build", "--script", str(path), "--out", str(tmp_path / "out")]) == 0

    args = ffmpeg_calls[0]
    inputs = [i for i, arg in enumerate(args) if arg == "-i"]
    first_option = min(i for i, arg in enumerate(args) if arg in {"-map", "-vf", "-c:v"})
    assert inputs == sorted(inputs)
    assert max(inputs) < first_option, args


def test_the_silent_track_is_cut_to_the_video_length(ffmpeg_calls, tmp_path):
    """anullsrc never ends on its own; without a bound the file grows until the disk is full."""
    path = _write_script(tmp_path, _script())

    pack.main(["build", "--script", str(path), "--out", str(tmp_path / "out")])

    args = ffmpeg_calls[0]
    assert "-shortest" not in args
    assert args[args.index("-t") + 1] == f"{3 * pack.SECONDS_PER_SLIDE:.3f}"


def test_the_audio_comes_from_the_silent_source_and_the_video_from_the_background(ffmpeg_calls, tmp_path):
    """Input 0 is the silent track and input 1 the picture; swapped, ffmpeg has nothing to encode."""
    path = _write_script(tmp_path, _script())

    pack.main(["build", "--script", str(path), "--out", str(tmp_path / "out")])

    args = ffmpeg_calls[0]
    sources = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
    assert sources[0].startswith("anullsrc=") and sources[1].startswith("gradients="), sources
    maps = [args[i + 1] for i, arg in enumerate(args) if arg == "-map"]
    assert maps == ["1:v", "0:a"], args


def test_a_keyframe_lands_every_two_seconds(ffmpeg_calls, tmp_path):
    """libx264's default leaves up to 8 s between keyframes; seeking and transcoding suffer."""
    path = _write_script(tmp_path, _script())

    pack.main(["build", "--script", str(path), "--out", str(tmp_path / "out")])

    args = ffmpeg_calls[0]
    assert int(args[args.index("-g") + 1]) == 2 * pack.FPS


def test_the_background_is_still_and_seeded(ffmpeg_calls, tmp_path):
    """Without speed=0 the gradient rotates; without a seed its phase is random per run."""
    path = _write_script(tmp_path, _script())

    pack.main(["build", "--script", str(path), "--out", str(tmp_path / "out")])

    gradients = [
        arg
        for args in ffmpeg_calls
        for arg in args
        if arg.startswith("gradients=")
    ]
    assert len(gradients) == 2  # one for the video, one for the cover
    for source in gradients:
        assert ":speed=0:" in source, source
        assert re.search(r":seed=\d+:", source), source  # a number, not -1 (random)


# ------------------------------------------------------------- what is on screen


def test_a_card_is_fully_gone_before_the_next_one_starts():
    """Two half-transparent pages of text on screen at once read as a double image."""
    slides = _script(3)["slides"]
    events = pack.build_ass(slides, 3 * pack.SECONDS_PER_SLIDE)

    spans = sorted(
        {tuple(line.split(",")[1:3]) for line in events.splitlines() if "Dialogue:" in line}
    )
    assert len(spans) == 3  # one span per card: every run of a card shares it
    for (_, end), (start, _) in zip(spans, spans[1:], strict=False):
        assert end == start  # the next card begins exactly when this one has ended


def test_every_run_of_a_card_moves_by_the_same_amount():
    """Lines that drift by different amounts stop reading as one card."""
    events = pack.build_ass(_script(1)["slides"], pack.SECONDS_PER_SLIDE)
    # Everything from \move up to the closing brace of the override block.
    moves = {
        line.split("\\move", 1)[1].split("}", 1)[0]
        for line in events.splitlines()
        if "Dialogue: 1," in line
    }
    assert moves == {"(0,18,0,0,0,5000)\\fad(350,350)"}


def test_the_page_number_does_not_move_with_the_card():
    events = pack.build_ass(_script(1)["slides"], pack.SECONDS_PER_SLIDE)
    page = [line for line in events.splitlines() if ",Page," in line]
    assert len(page) == 1
    assert "\\move(" not in page[0]
    # Top-centre aligned, or the number sits a half page to the right.
    assert f"\\an8\\pos({pack.WIDTH // 2},150)" in page[0]


def test_the_copy_on_a_card_cannot_inject_ass_markup():
    """A brace or a backslash in the copy would otherwise change every line after it."""
    slide = {"kicker": "k{1}", "title": "标题}}\\N", "lines": ["行{\\}"]}

    events = pack.build_ass([slide], pack.SECONDS_PER_SLIDE)

    # What follows the override block is the copy itself.
    texts = [run.split("\\fad(350,350)}", 1)[1] for run in events.splitlines() if "Dialogue: 1," in run]
    assert texts == ["k\\{1\\}", "标题\\}\\}\\\\N", "行\\{\\\\\\}"]


def test_a_card_without_a_title_is_refused():
    script = _script()
    script["slides"][0]["title"] = "  "

    problems = pack.check_limits(script)

    assert "第 1 页没有标题" in problems


def test_ass_markup_in_the_copy_cannot_break_the_layout():
    assert pack.escape("a{b}c\\d") == "a\\{b\\}c\\\\d"
    assert pack.escape("两行\n文字") == "两行\\N文字"


def test_a_cjk_character_counts_as_two_units():
    assert pack.units("ab") == 2
    assert pack.units("中文") == 4
    assert pack.units("中a") == 3


# --------------------------------------------------------- limits and the copy list


@pytest.mark.parametrize(
    ("field", "value", "fragment"),
    [
        ("title", "标" * 80, "标题 80 字"),
        ("desc", "字" * 250, "简介 250 字"),
        ("tags", ["签" * 200], "标签合计 200 字"),
        ("title", "   ", "标题不能为空"),
        ("tags", [], "至少一个标签"),
    ],
)
def test_a_field_at_or_over_the_official_limit_is_refused(field, value, fragment):
    script = _script()
    script[field] = value

    problems = pack.check_limits(script)

    assert any(fragment in problem for problem in problems), problems


def test_a_field_one_under_every_limit_passes():
    script = _script()
    script.update(title="标" * 79, desc="字" * 249, tags=["签" * 199])

    assert pack.check_limits(script) == []


def test_a_body_line_too_wide_for_one_line_is_refused():
    script = _script()
    script["slides"][1]["lines"][0] = "长" * 35  # 70 units; one line holds 34

    problems = pack.check_limits(script)

    assert any("第 2 页" in problem and "太长" in problem for problem in problems), problems


def test_build_refuses_to_write_anything_when_a_limit_is_exceeded(ffmpeg_calls, tmp_path):
    script = _script()
    script["title"] = "标" * 80
    path = _write_script(tmp_path, script)
    out = tmp_path / "out"

    assert pack.main(["build", "--script", str(path), "--out", str(out)]) == 1

    assert ffmpeg_calls == []
    assert not out.exists()


def test_the_copy_list_lists_everything_in_form_order(monkeypatch, tmp_path):
    out = tmp_path / "out"
    out.mkdir()

    pack.write_copy_list(_script(), 15.0, out)

    text = (out / "投稿清单.md").read_text(encoding="utf-8")
    order = ["上传文件", "标题", "分区", "简介", "标签", "自制", "15 秒"]
    positions = [text.index(fragment) for fragment in order]
    assert positions == sorted(positions)
    for expected in ("测试标题", "测试简介", "- 标签一", "- 标签二", "野生技术协会"):
        assert expected in text


# -------------------------------------------------------- the script file itself


def test_a_script_missing_a_field_names_the_field(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"title": "x"}), encoding="utf-8")

    with pytest.raises(RuntimeError, match="缺少字段：desc, tags"):
        pack.load_script(str(path))


def test_a_script_with_no_slides_is_refused(tmp_path):
    script = _script()
    script["slides"] = []
    path = _write_script(tmp_path, script)

    with pytest.raises(RuntimeError, match="至少要有一页"):
        pack.load_script(str(path))


def test_an_unreadable_script_is_a_usage_error_not_a_traceback(tmp_path, capsys):
    (tmp_path / "s.json").write_text("{not json", encoding="utf-8")

    assert pack.main(["check", "--script", str(tmp_path / "s.json")]) == 2

    assert "JSONDecodeError" in capsys.readouterr().err
