"""Exercise the real WeChat bundle and receipt code against a controlled platform."""

import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from PIL import Image
import pytest

from ai_ops.publishers import easel_draft
from ai_ops.publishers.easel_wechat import draft_result
from scripts import push_wechat_draft, render_wechat_draft, render_wechat_evidence


class PlatformDouble:
    def __init__(self, scenario):
        self.scenario = scenario
        self.requests = []
        self.saved = {}
        self.url = "https://mp.weixin.qq.com/cgi-bin/home?token=secret"
        self.request = self
        self.materials = {}

    def post(self, url, *, multipart=None, form=None, **_):
        if multipart:
            asset = multipart["file"]
            name = asset["name"]
            assert name.isascii()
            self.requests.append(name)
            if (self.scenario == "partial" or self.scenario == "retry" and self.requests.count(name) == 1
                    ) and name == "body-04.png":
                reply = {"base_resp": {"ret": 0}, "content": "no-cdn"}
            else:
                cdn = f"https://mmbiz.qpic.cn/{name}"
                self.materials[name] = asset["buffer"]
                reply = {"base_resp": {"ret": 0}, "content": {"media_id": "material", "cdn_url": cdn}}
        else:
            self.requests.append("create")
            assert "sub=create" in url
            assert "image-0" not in form["content0"] and "data:image" not in form["content0"]
            if self.scenario == "unknown":
                raise TimeoutError("secret cookie")
            if self.scenario == "missing_id":
                return SimpleNamespace(ok=True, json=lambda: {"ret": 0})
            self.saved["1234"] = {"title": form["title0"], "digest": form["digest0"],
                                  "html": form["content0"], "cover": form["cdn_1_1_url0"]}
            reply = {"ret": 0, "appMsgId": "1234"}
        return SimpleNamespace(ok=True, json=lambda: reply)

    def goto(self, url, **_):
        self.url = url
        self.requests.append("read")

    def wait_for_function(self, _script, *, arg, timeout):
        draft_id = parse_qs(urlsplit(self.url).query)["appmsgid"][0]
        assert arg == draft_id and timeout > 0
        if draft_id not in self.saved or self.scenario == "wrong_draft":
            raise TimeoutError("editor identity not confirmed")

    def evaluate(self, _script):
        draft_id = parse_qs(urlsplit(self.url).query)["appmsgid"][0]
        saved = self.saved[draft_id].copy()
        if self.scenario == "missing":
            saved["html"] = saved["html"].replace("<img ", "<span ", 1)
        if self.scenario == "wrong_order":
            saved["html"] = (saved["html"].replace("/body-01.png", "/swap")
                             .replace("/body-02.png", "/body-01.png").replace("/swap", "/body-02.png"))
        if self.scenario == "wrong_body":
            saved["html"] = saved["html"].replace("结束", "删改")
        if self.scenario == "wrong_cover":
            saved["cover"] = "https://mmbiz.qpic.cn/old.jpg"
        if self.scenario == "unreadable":
            raise TimeoutError("secret token")
        return saved


def proof(tmp_path):
    source = tmp_path / "原创校样"
    source.mkdir()
    cover = source / "方形封面.jpg"
    Image.new("RGB", (64, 64), "#d3965d").save(cover)
    originals = {}
    paragraphs = ["# 我做了个群答疑机器人，让钉仔先查资料再开口", "作者：测试作者\n摘要：受控校样"]
    for i in range(9):
        name = f"场景 {i + 1}.png"
        file = source / name
        Image.new("RGB", (30 + i, 24), (i, 35, 120)).save(file)
        originals[f"body-{i + 1:02d}.png"] = file.read_bytes()
        paragraphs.append(f"![配图 {i + 1}](<{name}>)\n*来源：受控测试图 {i + 1}*")
    paragraphs.append("结束")
    article = source / "实操.md"
    article.write_text("\n\n".join(paragraphs), encoding="utf-8")
    return article, cover, originals


@pytest.mark.parametrize("scenario,stage", [
    ("ok", "draft_only"), ("retry", "draft_only"), ("partial", "inline_upload_failed"),
    ("unknown", "draft_save_unknown"), ("missing_id", "draft_save_unknown"),
    ("missing", "draft_readback_failed"), ("wrong_order", "draft_readback_failed"),
    ("wrong_body", "draft_readback_failed"), ("wrong_cover", "draft_readback_failed"),
    ("unreadable", "draft_readback_failed"), ("wrong_draft", "draft_readback_failed"),
])
def test_nine_image_package_and_draft_receipt(tmp_path, monkeypatch, scenario, stage):
    article, cover, originals = proof(tmp_path)
    package = tmp_path / "排版包"
    report = render_wechat_draft.package(article, cover, package)
    assert report["assets_expected"] == report["images_expected"] == 9
    assert "受控校样" == report["digest"]
    html = (package / "draft.html").read_text()
    assert html.count("来源：受控测试图") == 9 and "base64" not in html
    assert str(tmp_path) not in html
    platform = PlatformDouble(scenario)
    monkeypatch.setattr(easel_draft, "sleep", lambda _: None)

    def run(args):
        draft = easel_draft.prepare(args.title, args.digest, args.html, args.cover, args.expected_images)
        return easel_draft.create_verified(platform, "fixture", {"user_name": "fixture", "ticket": "fixture"}, draft)

    monkeypatch.setattr(push_wechat_draft, "run", run)
    receipt = tmp_path / "receipt.json"
    saved = push_wechat_draft.push(package, receipt, "controlled", False, account="fixture")
    assert json.loads(receipt.read_text()) == saved
    assert saved["stage"] == stage
    assert "secret" not in receipt.read_text()
    assert platform.requests.count("create") == (stage != "inline_upload_failed")
    with pytest.raises(FileExistsError):
        push_wechat_draft.push(package, receipt, "controlled", False, account="fixture")
    assert platform.requests.count("create") == (stage != "inline_upload_failed")
    if stage == "draft_only":
        assert saved["images_uploaded"] == saved["images_read_back"] == 9
        assert all(platform.materials[key] == original for key, original in originals.items())
        assert platform.requests[-2:] == ["create", "read"]
    if stage == "inline_upload_failed":
        assert platform.requests.count("body-04.png") == 3 and saved["images_uploaded"] == 3
    assert "delete" not in platform.requests


def test_preflight_and_wrong_receipt_count(tmp_path):
    article, cover, _ = proof(tmp_path)
    broken = tmp_path / "bad"
    (article.parent / "场景 3.png").unlink()
    with pytest.raises(OSError):
        render_wechat_draft.package(article, cover, broken)
    assert not broken.exists()
    html = tmp_path / "draft.html"
    html.write_text('<img src="data:image/png;base64,eA==">')
    with pytest.raises(ValueError, match="第 1 张"):
        easel_draft.prepare("题目", "", html, cover, 1)
    with pytest.raises(ValueError, match="数量"):
        easel_draft.prepare("题目", "", html, cover, 2)
    html.write_text("<p>正文</p>")
    Image.new("RGB", (50, 49)).save(cover)
    with pytest.raises(ValueError, match="1:1"):
        easel_draft.prepare("题目", "", html, cover, 0)
    response = dict(stage="draft_verified", media_id="1234", images_expected=9, images_read_back=8,
                    images_uploaded=9, assets_expected=9, body_match=True, image_match=True,
                    title_match=True, digest_match=True, cover_match=True)
    assert draft_result(response, 9).raw_response["stage"] == "draft_readback_failed"


def test_redacted_chat_and_verbatim_source(tmp_path):
    source = tmp_path / "input.json"
    source.write_text(json.dumps([{"time": "08:15", "sender": "私有昵称",
                                  "text": "私有昵称说 <实际输出>，token=private-value"}]))
    text = render_wechat_evidence.evidence_text(source, "chat", [])
    svg, _, _ = render_wechat_evidence.render_svg(text, "chat", "受控群聊")
    assert "发言人 1" in svg and "&lt;实际输出&gt;" in svg
    assert "私有昵称" not in svg and "private-value" not in svg
    source.write_text("print('<输出>')\n    # 原始缩进\n")
    text = render_wechat_evidence.evidence_text(source, "code", [])
    assert "    # 原始缩进" in text


def replay_private_proof(source: Path, cover: Path, output: Path, captions):
    """Optional local replay. Real files stay outside the repo and outside any upload transport."""
    meta = render_wechat_draft.package(source, cover, output, captions, fit_cover=True)
    draft = easel_draft.prepare(meta["title"], meta["digest"], output / "draft.html",
                                output / meta["cover"], meta["images_expected"])
    platform = PlatformDouble("ok")
    saved = easel_draft.create_verified(platform, "fixture", {"user_name": "fixture", "ticket": "fixture"}, draft)
    return draft_result(saved, meta["images_expected"]).raw_response
