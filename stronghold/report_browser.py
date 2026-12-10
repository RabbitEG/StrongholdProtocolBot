"""Capture local, server-generated HTML replies as PNGs."""

from __future__ import annotations

import re
from threading import Lock


REPORT_WIDTH = 650
REPORT_MAX_HEIGHT = 2700
REPORT_MAX_PAGES = 40
_MAX_HTML_BYTES = 48 * 1024 * 1024
_MAX_PNG_BYTES = 3 * 1024 * 1024
_HEAD = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_OFFLINE_POLICY = (
    '<meta http-equiv="Content-Security-Policy" '
    'content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; '
    'font-src data:; base-uri \'none\'; form-action \'none\'">'
)
_SCREENSHOT_SLOT = Lock()


class ReportBrowserError(ValueError):
    """A complete local image could not be captured."""


class ReportPageTooTall(ReportBrowserError):
    """A report page needs more page breaks before it can be captured."""


def _offline_html(html: str) -> str:
    head = _HEAD.search(html)
    if head is None:
        raise ReportBrowserError("回复页面缺少 HTML head")
    return html[:head.end()] + _OFFLINE_POLICY + html[head.end():]


def render_report_pages(html: list[str]) -> list[bytes]:
    """Render trusted app templates with local data and a private browser context."""
    if not 1 <= len(html) <= REPORT_MAX_PAGES:
        raise ReportBrowserError(f"回复必须包含 1 到 {REPORT_MAX_PAGES} 页")
    if sum(len(page.encode("utf-8")) for page in html) > _MAX_HTML_BYTES:
        raise ReportBrowserError("回复页面内嵌数据过大")
    pages = [_offline_html(page) for page in html]

    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError as exc:
        raise ReportBrowserError("本机未安装 Playwright") from exc

    if not _SCREENSHOT_SLOT.acquire(timeout=20):
        raise ReportBrowserError("图片渲染忙，请稍后重试")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, chromium_sandbox=True, timeout=8000)
            try:
                context = browser.new_context(
                    viewport={"width": REPORT_WIDTH, "height": 64}, device_scale_factor=2,
                    java_script_enabled=False, offline=True, service_workers="block",
                    locale="zh-CN", color_scheme="light", reduced_motion="reduce",
                )
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                images = []
                for index, document in enumerate(pages, 1):
                    page.set_content(document, wait_until="load", timeout=6000)
                    width, height = page.evaluate("""() => [
                        document.documentElement.scrollWidth,
                        document.documentElement.scrollHeight
                    ]""")
                    if width > REPORT_WIDTH or height > REPORT_MAX_HEIGHT:
                        reason = f"第 {index} 页尺寸 {width}×{height}，截图上限 {REPORT_WIDTH}×{REPORT_MAX_HEIGHT}"
                        if width <= REPORT_WIDTH:
                            raise ReportPageTooTall(reason)
                        raise ReportBrowserError(reason)
                    png = page.screenshot(type="png", full_page=True, animations="disabled", timeout=8000)
                    if len(png) > _MAX_PNG_BYTES:
                        raise ReportBrowserError(f"第 {index} 页 PNG 为 {len(png)} 字节，超过上限 {_MAX_PNG_BYTES}")
                    images.append(png)
                return images
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise ReportBrowserError(f"本机 Chromium 未能完成截图，{str(exc).splitlines()[0][:240]}") from exc
    finally:
        _SCREENSHOT_SLOT.release()
