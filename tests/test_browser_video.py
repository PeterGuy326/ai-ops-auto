"""Browser-RPA video publisher: the flow, its receipts and its failure boundaries.

No browser is launched. The page is a fake that records what the publisher
does and answers the same calls the real page would, so the tests pin what
must never regress: a success needs the platform's own post id, a click
without a receipt is "unknown" and must not be retried, and nothing writes
before the login profile exists.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_ops.core.enums import AccountHealth, ContentType, Platform
from ai_ops.core.schemas import PublishContent
from ai_ops.publishers import browser_video as bv


# ------------------------------------------------------------------ helpers


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str) -> None:
        self.page = page
        self.selector = selector

    @property
    def first(self) -> "FakeLocator":
        return self

    async def wait_for(self, state: str = "visible", timeout: int = 0) -> None:
        self.page.waits.append((self.selector, state))
        if self.selector not in self.page.present:
            raise TimeoutError(self.selector)

    async def fill(self, text: str) -> None:
        self.page.filled.append((self.selector, text))

    async def click(self, timeout: int = 0, trial: bool = False) -> None:
        if self.selector not in self.page.present:
            raise TimeoutError(self.selector)
        error = self.page.click_errors.get(self.selector)
        if error is not None:
            raise error
        if not trial:
            self.page.clicked.append(self.selector)

    async def press(self, key: str) -> None:
        self.page.pressed.append((self.selector, key))

    async def set_input_files(self, path: str) -> None:
        self.page.files.append((self.selector, path))

    async def count(self) -> int:
        return 1 if self.selector in self.page.present else 0

    async def is_visible(self) -> bool:
        return self.selector in self.page.present


class FakeResponse:
    def __init__(self, payload, status=200) -> None:
        self.payload = payload
        self.status = status
        self.ok = 200 <= status < 300

    async def json(self):
        return self.payload


class _Awaitable:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        async def _get():
            return self._value

        return _get().__await__()


class FakeExpect:
    def __init__(self, value=None, error: Exception | None = None) -> None:
        self.value = _Awaitable(value)
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        if self.error is not None:
            raise self.error
        return False


class FakePage:
    def __init__(self, url="about:blank", present=(), payload=None, submit_error=None):
        self.url = url
        self.present = set(present)
        self.payload = payload
        self.submit_error = submit_error
        self.click_errors: dict[str, Exception] = {}
        self.waits: list[tuple[str, str]] = []
        self.goto_calls: list[str] = []
        self.files: list[tuple[str, str]] = []
        self.filled: list[tuple[str, str]] = []
        self.clicked: list[str] = []
        self.pressed: list[tuple[str, str]] = []
        self.expect_calls: list = []

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    async def goto(self, url: str, **kwargs) -> FakeResponse:
        self.goto_calls.append(url)
        return FakeResponse(None)

    async def wait_for_timeout(self, _ms: int) -> None:
        return None

    def expect_response(self, predicate, timeout: int = 0) -> FakeExpect:
        self.expect_calls.append(predicate)
        if self.submit_error is not None:
            return FakeExpect(error=self.submit_error)
        return FakeExpect(FakeResponse(self.payload))


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(bv.asyncio, "sleep", _noop)


def _content(tmp_path: Path, **overrides) -> PublishContent:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"\x00" * 64)
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"\xff" * 64)
    extra: dict = {"cover": str(cover)}
    if isinstance(overrides.get("extra"), dict):
        extra.update(overrides.pop("extra"))
    base = {
        "title": "测试标题",
        "body": "测试简介",
        "content_type": ContentType.VIDEO,
        "videos": [str(video)],
        "tags": ["标签一", "标签二"],
        "extra": extra,
    }
    base.update(overrides)
    return PublishContent(**base)


_BILI = bv.SITES[Platform.BILIBILI]
ALL_FORM = set(bv.SEL_VIDEO_INPUT) | set(bv.SEL_TITLE) | set(bv.SEL_DESC) \
    | set(bv.SEL_TAG_INPUT) | set(bv.SEL_SUBMIT) \
    | set(_BILI.cover_open) | set(_BILI.cover_upload) | set(_BILI.cover_image_input) \
    | set(_BILI.cover_done) | set(_BILI.cover_sync) | set(_BILI.cover_preview)


# ---------------------------------------------------------------- pure parts


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"code": 0, "data": {"bvid": "BV1xx411c7mD"}}, "BV1xx411c7mD"),
        ({"result": 1, "video_info": {"photo_id": "3xwn3k"}}, None),
        ({"data": {"photo_id": "3xwn3k"}}, "3xwn3k"),
        ({"code": 0, "data": {"bvid": "   "}}, None),
        ({"code": 0}, None),
        ("not-json", None),
        (None, None),
    ],
)
def test_a_receipt_id_comes_only_from_the_submit_response(payload, expected):
    assert bv._receipt_id(payload) == expected


@pytest.mark.parametrize(
    ("platform", "payload", "expected"),
    [
        (Platform.DOUYIN, {"status_code": 0, "aweme_id": "7400000000000000001"}, "7400000000000000001"),
        (Platform.XIAOHONGSHU, {"data": {"note_id": "66f0"}}, "66f0"),
        (Platform.XIAOHONGSHU, {"data": {"id": "66f1"}}, "66f1"),
        (Platform.WECHAT_VIDEO, {"data": {"objectId": "1390000000"}}, "1390000000"),
        (Platform.DOUYIN, {"status_code": 0, "aweme_id": " "}, None),
    ],
)
def test_each_platform_reads_the_id_from_its_own_response_shape(platform, payload, expected):
    assert bv._receipt_id(payload, bv.SITES[platform].receipt_id_keys) == expected


@pytest.mark.parametrize("platform", sorted(bv.SITES, key=lambda p: p.value))
def test_every_site_has_a_complete_flow_and_a_receipt_path(platform):
    site = bv.SITES[platform]

    assert site.receipt_paths and all(path.startswith("/") for path in site.receipt_paths)
    assert site.post_url == "" or "{post_id}" in site.post_url
    assert site.video_input and site.title and site.submit and site.login_wall
    assert site.receipt_id_keys


def test_the_receipt_message_is_short_and_carries_no_payload():
    message = bv._receipt_message({"code": -400, "message": "x" * 400})

    assert "code=-400" in message
    assert len(message) < 130


def test_a_login_url_is_recognised():
    assert bv._is_login_url("https://passport.bilibili.com/login?gourl=x")
    assert not bv._is_login_url("https://member.bilibili.com/platform/upload/video/frame")


def test_a_logged_out_marker_is_detected_even_when_the_url_looks_normal():
    # Douyin's logged-out page is https://creator.douyin.com/ — no "login" in
    # the URL — so the marker, not the URL, has to decide.
    site = bv.SITES[Platform.DOUYIN]
    marker = site.logged_out_markers[0]

    assert asyncio.run(bv._is_logged_out(FakePage(present={marker}), site)) is True
    assert asyncio.run(bv._is_logged_out(FakePage(), site)) is False


_DOUYIN = bv.SITES[Platform.DOUYIN]


@pytest.mark.parametrize(("markers", "expected"), [
    ((), AccountHealth.UNKNOWN),
    (_DOUYIN.signed_in_markers, AccountHealth.HEALTHY),
    (_DOUYIN.signed_in_markers + _DOUYIN.logged_out_markers, AccountHealth.EXPIRED),
])
async def test_douyin_home_requires_an_authenticated_control(markers, expected):
    page = FakePage(url=_DOUYIN.home_url, present=markers)
    assert await bv.creator_home_health(page, _DOUYIN) is expected


async def test_douyin_upload_page_checks_same_url_login_wall_before_set_input(tmp_path):
    publisher = bv.BrowserVideoPublisher(Platform.DOUYIN)
    page = FakePage(url=_DOUYIN.upload_url, present=_DOUYIN.logged_out_markers + _DOUYIN.video_input)
    content = _content(tmp_path)
    result = await publisher._do_publish(page, content, Path(content.videos[0]))
    assert not result.success and not result.outcome_uncertain
    assert page.files == [] and page.expect_calls == []


@pytest.mark.parametrize(("payload", "status", "accepted"), [
    ({"status_code": 0, "aweme_id": "7400000000000000001"}, 200, True),
    ({"status_code": 0}, 200, False),
    ({"status_code": False, "aweme_id": "123"}, 200, False),
    ({"status_code": 1, "aweme_id": "123", "status_msg": "private-data"}, 200, False),
    ({"status_code": 0, "aweme_id": "123"}, 502, False),
    ({"status_code": 0, "aweme_id": "123?token=private-data"}, 200, False),
])
def test_douyin_receipt_requires_a_positive_status_and_numeric_identity(tmp_path, payload, status, accepted):
    publisher = bv.BrowserVideoPublisher(Platform.DOUYIN)
    result = publisher._douyin_receipt(FakeResponse(payload, status), payload, _content(tmp_path), {})
    assert result.success is accepted
    assert result.outcome_uncertain is not accepted
    assert result.retryable is False
    assert result.platform_post_id == (payload["aweme_id"] if accepted else None)
    assert "private-data" not in result.model_dump_json()


def test_douyin_accepts_only_responses_to_its_creator_center_submit_request():
    publisher = bv.BrowserVideoPublisher(Platform.DOUYIN)
    path = _DOUYIN.receipt_paths[0]

    def matches(url, method="POST"):
        return publisher._matches_submit_response(SimpleNamespace(
            url=url, request=SimpleNamespace(method=method),
        ))

    assert matches(f"https://creator.douyin.com{path}/?example=1")
    assert not matches(f"https://creator.douyin.com{path}", "GET")
    assert not matches(f"https://example.test{path}")
    assert not matches(f"https://creator.douyin.com{path}_preview")
    assert not matches(f"https://creator.douyin.com/other?url={path}")


async def test_douyin_error_after_click_trial_remains_unknown(tmp_path, monkeypatch):
    class InterruptedClick(FakeLocator):
        async def click(self, timeout=0, trial=False):
            if self.selector in _DOUYIN.submit and not trial:
                raise TimeoutError("page closed during actual click")
            await super().click(timeout, trial)

    page = FakePage(url=_DOUYIN.upload_url, present=(
        *_DOUYIN.video_input, *_DOUYIN.title, *_DOUYIN.desc, *_DOUYIN.submit,
    ))
    monkeypatch.setattr(page, "locator", lambda selector: InterruptedClick(page, selector))
    content = _content(tmp_path)
    result = await bv.BrowserVideoPublisher(Platform.DOUYIN)._do_publish(
        page, content, Path(content.videos[0]),
    )
    assert not result.success and result.outcome_uncertain and not result.retryable
    assert result.raw_response["write_started"] is True


def test_douyin_registry_prioritizes_approved_open_api_before_browser(monkeypatch):
    monkeypatch.setattr(bv.settings, "douyin_open_api_enabled", True)
    monkeypatch.setattr(bv.settings, "browser_video_publisher_enabled", True)

    assert kinds_of_registry(Platform.DOUYIN) == [
        bv.PublisherKind.DOUYIN_OPEN_API,
        bv.PublisherKind.BROWSER_RPA,
        bv.PublisherKind.SOCIAL_AUTO_UPLOAD,
    ]


def test_a_profile_name_cannot_escape_the_profile_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(bv.settings, "data_dir", tmp_path)

    with pytest.raises(ValueError):
        bv._profile_dir(Platform.BILIBILI, 1, {"profile": "../secrets"})


def test_the_account_id_names_the_profile_so_login_and_publish_agree(tmp_path, monkeypatch):
    monkeypatch.setattr(bv.settings, "data_dir", tmp_path)

    directory = bv._profile_dir(Platform.BILIBILI, 7, {})

    assert directory.name == "bilibili_acc_7"


# ------------------------------------------------------------- refusal paths


def test_a_non_video_post_is_refused_before_any_browser(tmp_path):
    publisher = bv.BrowserVideoPublisher(Platform.BILIBILI)
    content = _content(tmp_path, content_type=ContentType.LONG_ARTICLE, videos=[])

    result = asyncio.run(publisher.publish(1, {}, content))

    assert result.success is False
    assert result.effect_applied is False


def test_more_than_one_video_is_refused(tmp_path):
    publisher = bv.BrowserVideoPublisher(Platform.BILIBILI)
    content = _content(tmp_path, videos=[str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")])

    result = asyncio.run(publisher.publish(1, {}, content))

    assert result.success is False
    assert "一个本地视频" in result.error


def test_a_missing_video_file_is_a_definite_failure(tmp_path):
    publisher = bv.BrowserVideoPublisher(Platform.BILIBILI)
    content = _content(tmp_path, videos=[str(tmp_path / "absent.mp4")])

    result = asyncio.run(publisher.publish(1, {}, content))

    assert result.success is False
    assert result.effect_applied is False
    assert result.retryable is True


def test_no_login_profile_means_no_browser_and_no_write(tmp_path, monkeypatch):
    monkeypatch.setattr(bv.settings, "data_dir", tmp_path)
    publisher = bv.BrowserVideoPublisher(Platform.BILIBILI)

    result = asyncio.run(publisher.publish(1, {}, _content(tmp_path)))

    assert result.success is False
    assert result.effect_applied is False
    # No write happened, so the worker may fall back; it is not an unknown.
    assert result.retryable is True
    assert result.outcome_uncertain is False
    assert "browser_login" in result.error


def test_only_platforms_with_a_flow_can_be_constructed():
    with pytest.raises(ValueError):
        bv.BrowserVideoPublisher(Platform.ZHIHU)


def test_the_registry_gate_and_priority_over_sau(monkeypatch):
    from ai_ops.config import settings
    from ai_ops.publishers.registry import build_default_registry

    monkeypatch.setattr(settings, "browser_video_publisher_enabled", False)
    assert bv.BrowserVideoPublisher not in [
        type(p) for p in build_default_registry().resolve(Platform.BILIBILI)
    ]

    monkeypatch.setattr(settings, "browser_video_publisher_enabled", True)
    kinds = [p.kind for p in build_default_registry().resolve(Platform.BILIBILI)]
    # The browser flow is tried before the SAU fallback and every implemented
    # site is registered with the same kind.
    assert kinds[0] is bv.PublisherKind.BROWSER_RPA
    assert kinds[-1] is bv.PublisherKind.SOCIAL_AUTO_UPLOAD
    for platform in (Platform.BILIBILI, Platform.DOUYIN, Platform.XIAOHONGSHU,
                     Platform.WECHAT_VIDEO):
        assert kinds_of_registry(platform)[0] is bv.PublisherKind.BROWSER_RPA


def kinds_of_registry(platform):
    from ai_ops.publishers.registry import build_default_registry

    return [p.kind for p in build_default_registry().resolve(platform)]


# ---------------------------------------------------------------- the flow


def _publish_with(page: FakePage, tmp_path: Path):
    publisher = bv.BrowserVideoPublisher(Platform.BILIBILI)
    return asyncio.run(publisher._do_publish(page, _content(tmp_path), tmp_path / "v.mp4"))


def test_a_login_wall_stops_before_the_file_is_selected(tmp_path):
    page = FakePage(url="https://passport.bilibili.com/login")

    result = _publish_with(page, tmp_path)

    assert result.success is False
    assert result.effect_applied is False
    assert result.retryable is True
    assert result.outcome_uncertain is False
    assert page.files == []


def test_the_video_is_uploaded_and_the_copy_is_filled(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1xx411c7mD"}})

    result = _publish_with(page, tmp_path)

    assert page.files and page.files[0][1].endswith("v.mp4")
    # B站's file input is display:none behind a styled button; waiting for
    # "visible" would time out even though set_input_files works.
    video_selector = page.files[0][0]
    assert (video_selector, "attached") in page.waits
    filled = dict(page.filled)
    title_selector = next(s for s in bv.SEL_TITLE if s in filled)
    assert filled[title_selector] == "测试标题"
    tag_selector = next(s for s in bv.SEL_TAG_INPUT if s in dict(page.filled))
    assert [text for selector, text in page.filled if selector == tag_selector] == [
        "标签一",
        "标签二",
    ]
    assert [key for selector, key in page.pressed if selector == tag_selector] == ["Enter", "Enter"]
    assert result.success is True
    assert result.platform_post_id == "BV1xx411c7mD"
    assert result.platform_url == "https://www.bilibili.com/video/BV1xx411c7mD"


def test_a_required_category_is_picked_by_its_visible_name(tmp_path):
    opener = bv.SITES[Platform.BILIBILI].category[0]
    option = 'li:has-text("野生技术协会")'
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM | {opener, option},
                    payload={"code": 0, "data": {"bvid": "BV1"}})

    result = asyncio.run(
        bv.BrowserVideoPublisher(Platform.BILIBILI)._do_publish(
            page, _content(tmp_path, extra={"tid_name": "野生技术协会"}), tmp_path / "v.mp4"
        )
    )

    assert opener in page.clicked
    assert option in page.clicked
    assert result.success is True
    assert result.raw_response["steps"]["category"] == "野生技术协会"


def test_a_two_level_category_falls_back_to_the_group_the_page_exposes(tmp_path):
    # 2026-11-29: B站's new upload page lists only top-level 分区 (科技数码), so
    # a tid_name that lives under one is reached by picking the group and
    # saying so, rather than failing the whole form.
    opener = bv.SITES[Platform.BILIBILI].category[0]
    parent_option = 'div.drop-list-v2-item:has-text("科技数码")'
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM | {opener, parent_option},
                    payload={"code": 0, "data": {"bvid": "BV1"}})

    result = asyncio.run(
        bv.BrowserVideoPublisher(Platform.BILIBILI)._do_publish(
            page,
            _content(
                tmp_path,
                extra={"tid_name": "野生技术协会", "category_parent": "科技数码"},
            ),
            tmp_path / "v.mp4",
        )
    )

    assert parent_option in page.clicked
    assert result.raw_response["steps"]["category"] == "科技数码（无二级 野生技术协会）"
    assert result.success is True


def test_a_named_declaration_is_clicked_verbatim(tmp_path):
    opener = bv.SITES[Platform.BILIBILI].declaration[0]
    option = 'li.bcc-option:has-text("内容无需标注")'
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM | {opener, option},
                    payload={"code": 0, "data": {"bvid": "BV1"}})

    result = asyncio.run(
        bv.BrowserVideoPublisher(Platform.BILIBILI)._do_publish(
            page,
            _content(tmp_path, extra={"declaration": "内容无需标注"}),
            tmp_path / "v.mp4",
        )
    )

    assert opener in page.clicked
    assert option in page.clicked
    assert result.raw_response["steps"]["declaration"] == "内容无需标注"
    assert result.success is True


def test_the_cover_goes_through_the_sites_own_picker(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})

    result = _publish_with(page, tmp_path)

    site = bv.SITES[Platform.BILIBILI]
    assert site.cover_open[0] in page.clicked
    assert site.cover_upload[0] in page.clicked
    assert any(path.endswith("cover.jpg") for _selector, path in page.files)
    assert result.raw_response["steps"]["cover"] is True
    assert result.success is True


def test_a_required_cover_is_checked_before_the_submit_click(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})

    result = asyncio.run(
        bv.BrowserVideoPublisher(Platform.BILIBILI)._do_publish(
            page, _content(tmp_path, extra={"cover": ""}), tmp_path / "v.mp4"
        )
    )

    # Without a cover the real page ignores 立即投稿 and sends no request, so
    # this is a definite "nothing written" failure, not an unknown outcome.
    assert result.success is False
    assert result.effect_applied is False
    assert result.retryable is True
    assert result.outcome_uncertain is False
    assert result.raw_response["steps"]["cover"] == "none"
    assert bv.SEL_SUBMIT[0] not in page.clicked


def test_an_unset_declaration_is_not_guessed(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})

    result = _publish_with(page, tmp_path)

    assert result.raw_response["steps"]["declaration"] == "none"
    assert not any("bcc-option" in clicked for clicked in page.clicked)


def test_a_category_that_cannot_be_picked_is_recorded_not_hidden(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})

    result = asyncio.run(
        bv.BrowserVideoPublisher(Platform.BILIBILI)._do_publish(
            page, _content(tmp_path, extra={"tid_name": "野生技术协会"}), tmp_path / "v.mp4"
        )
    )

    assert result.raw_response["steps"]["category"].startswith("failed:")
    assert result.success is True  # the form's own submit receipt still decides


def test_a_submit_response_without_an_id_is_unknown_not_success(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {}})

    result = _publish_with(page, tmp_path)

    assert result.success is False
    assert result.effect_applied is True
    assert result.outcome_uncertain is True
    assert result.retryable is False


def test_a_submit_button_that_never_becomes_clickable_is_a_definite_failure(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})
    page.click_errors[bv.SEL_SUBMIT[0]] = TimeoutError("disabled")

    result = _publish_with(page, tmp_path)

    assert result.success is False
    assert result.effect_applied is False
    assert result.outcome_uncertain is False
    assert result.retryable is True
    assert result.raw_response["write_started"] is False


def test_a_click_without_any_receipt_is_unknown_and_not_retried(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, submit_error=TimeoutError("no response"))

    result = _publish_with(page, tmp_path)

    assert result.success is False
    assert result.outcome_uncertain is True
    assert result.retryable is False
    assert result.raw_response["write_started"] is True


def test_the_submit_is_matched_on_the_platform_s_receipt_path(tmp_path):
    page = FakePage(url="https://member.bilibili.com/platform/upload/video/frame",
                    present=ALL_FORM, payload={"code": 0, "data": {"bvid": "BV1"}})

    _publish_with(page, tmp_path)

    predicate = page.expect_calls[0]
    assert predicate(SimpleNamespace(url="https://member.bilibili.com/x/vu/web/add?t=1"))
    assert not predicate(SimpleNamespace(url="https://member.bilibili.com/x/vu/web/cover"))
