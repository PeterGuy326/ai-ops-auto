import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ai_ops.news.cli_commands import news_app
from ai_ops.news.writing_samples import check_writing_samples


@pytest.fixture
def corpus(tmp_path):
    def article(name: str, body: str) -> Path:
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        return path

    samples = [article(f"{index}.md", f"样本正文第{index}篇。") for index in range(3)]
    return samples, article("draft.md", "初" * 1001), article("final.md", "人工定稿。")


def test_cli_reports_separate_sets_without_the_text(corpus):
    samples, draft, final = corpus
    args = ["check-writing-samples", "--draft", str(draft), "--final", str(final)]
    for path in samples:
        args.extend(["--sample", str(path)])
    result = CliRunner().invoke(news_app, args)
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert len(data["references"]) == 3
    assert data["holdout"]["draft"]["characters"] == 1001
    assert data["holdout"]["human_final"]["file"] == "final.md"
    assert "样本正文" not in result.stdout


@pytest.mark.parametrize("member", ["draft", "final"])
def test_copy_of_holdout_at_another_path_is_rejected(corpus, member):
    samples, draft, final = corpus
    copy = (draft if member == "draft" else final).read_text(encoding="utf-8")
    samples[0].write_text("\n ".join(copy), encoding="utf-8-sig")
    with pytest.raises(ValueError, match="独立"):
        check_writing_samples(samples, draft, final)


def test_duplicate_references_are_rejected(corpus):
    samples, draft, final = corpus
    with pytest.raises(ValueError, match="重复"):
        check_writing_samples([samples[0], samples[1], samples[0]], draft, final)


def test_holdout_length_excludes_whitespace(corpus):
    samples, draft, final = corpus
    draft.write_text("初\n" * 1000, encoding="utf-8")
    with pytest.raises(ValueError, match="1,000"):
        check_writing_samples(samples, draft, final)
