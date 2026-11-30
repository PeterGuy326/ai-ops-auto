"""Open one archived draft in its signed-in local WeChat editor."""
import asyncio
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.async_api import Error, async_playwright

_lock = asyncio.Lock()
_engine = None
_contexts = {}


async def open_draft(profile, account, draft_id, index, title):
    global _engine
    if not str(draft_id).isascii() or not str(draft_id).isdigit() or not isinstance(index, int) or index < 0:
        raise ValueError("草稿编号无效")
    path = Path(profile).resolve()
    if not path.is_dir():
        raise ValueError("请先在账号页连接这个公众号")
    async with _lock:
        if _engine is None:
            _engine = await async_playwright().start()
        ctx = _contexts.get(path)
        if ctx is None:
            from ..runtime.playwright_factory import get_launch_kwargs
            options = {**get_launch_kwargs(), "headless": False}
            if not options.get("channel") and Path("/opt/google/chrome/chrome").is_file():
                options["executable_path"] = "/opt/google/chrome/chrome"
            try:
                ctx = await _engine.chromium.launch_persistent_context(str(path), **options)
            except Error:
                raise ValueError("公众号窗口正被占用，请关闭该账号的其他本地采集窗口后重试") from None
            _contexts[path] = ctx
            ctx.on("close", lambda _: _contexts.pop(path, None))
        page = await ctx.new_page()
        try:
            await page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded", timeout=15000)
            await page.get_by_text(account, exact=True).first.wait_for(state="attached", timeout=7000)
            home = urlsplit(page.url)
            token = parse_qs(home.query).get("token")
            if home.hostname != "mp.weixin.qq.com" or home.path != "/cgi-bin/home" or not token:
                raise ValueError("请先登录对应的公众号")
            params = urlencode(dict(t="media/appmsg_edit", action="edit", type=77, isMul=1,
                                    appmsgid=draft_id, token=token[0], lang="zh_CN"))
            await page.goto("https://mp.weixin.qq.com/cgi-bin/appmsg?" + params,
                            wait_until="domcontentloaded", timeout=20000)
            await page.wait_for_function("window.wx?.cgiData?.multi_appmsg_data?.length", timeout=10000)
            actual = await page.evaluate("""i => [String(wx.cgiData.app_id),
                wx.cgiData.multi_appmsg_data[i]?.title]""", index)
            if actual[0] != str(draft_id) or " ".join((actual[1] or "").split()) != " ".join(title.split()):
                raise ValueError("平台草稿已移动或改名，请重新核对该篇稿件")
            if index:
                card = page.locator(".js_appmsg_item").nth(index)
                await card.click(timeout=5500)
                await page.wait_for_function(
                    "i => document.querySelectorAll('.js_appmsg_item')[i]?.classList.contains('current')",
                    arg=index, timeout=5000)
            await page.bring_to_front()
        except (ValueError, Error) as exc:
            await page.close()
            if isinstance(exc, ValueError):
                raise
            raise ValueError("未能打开这篇草稿，请检查公众号登录状态") from None


async def close_windows():
    global _engine
    for ctx in list(_contexts.values()):
        await ctx.close()
    if _engine:
        await _engine.stop()
        _engine = None
