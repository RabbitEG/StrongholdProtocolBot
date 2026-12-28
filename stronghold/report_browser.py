"""Capture local, server-generated HTML replies as PNGs or a text PDF."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Lock


REPORT_WIDTH = 650
REPORT_MAX_HEIGHT = 2700
REPORT_MAX_PAGES = 40
_MAX_HTML_BYTES = 48 * 1024 * 1024
_MAX_PNG_BYTES = 3 * 1024 * 1024
_PDF_UNITE = "/usr/bin/pdfunite"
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


def _page_batches(html: list[str]):
    """Bound each browser context while preserving the original page order."""
    if not html:
        raise ReportBrowserError("回复必须至少包含 1 页")
    batch, size = [], 0
    for page in html:
        if not isinstance(page, str):
            raise ReportBrowserError("回复页面必须为字符串")
        page_size = len(page.encode("utf-8"))
        if page_size > _MAX_HTML_BYTES:
            raise ReportBrowserError("单页回复内嵌数据过大")
        if batch and (len(batch) >= REPORT_MAX_PAGES or size + page_size > _MAX_HTML_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(_offline_html(page))
        size += page_size
    if batch:
        yield batch


def render_report_pages(html: list[str]) -> list[bytes]:
    """Render trusted app templates with local data and a private browser context."""
    batches = list(_page_batches(html))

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
                images = []
                for batch in batches:
                    context = browser.new_context(
                        viewport={"width": REPORT_WIDTH, "height": 64}, device_scale_factor=2,
                        java_script_enabled=False, offline=True, service_workers="block",
                        locale="zh-CN", color_scheme="light", reduced_motion="reduce",
                    )
                    try:
                        context.route("**/*", lambda route: route.abort())
                        page = context.new_page()
                        for document in batch:
                            index = len(images) + 1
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
                    finally:
                        context.close()
                return images
            finally:
                browser.close()
    except PlaywrightError as exc:
        raise ReportBrowserError(f"本机 Chromium 未能完成截图，{str(exc).splitlines()[0][:240]}") from exc
    finally:
        _SCREENSHOT_SLOT.release()


def _write_private(path: Path, content: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)


def _merge_pdf_files(files: list[Path], directory: Path) -> bytes:
    """Merge bounded groups without losing ordering or exposing temporary files."""
    level = 0
    while len(files) > 1:
        merged = []
        for index in range(0, len(files), REPORT_MAX_PAGES):
            group = files[index:index + REPORT_MAX_PAGES]
            if len(group) == 1:
                merged.append(group[0])
                continue
            output = directory / f"merged-{level}-{index}.pdf"
            try:
                result = subprocess.run([_PDF_UNITE, *(str(path) for path in group), str(output)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        timeout=120, check=False)
            except FileNotFoundError as exc:
                raise ReportBrowserError("本机没有 pdfunite，无法合并多页 PDF") from exc
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ReportBrowserError("PDF 合并工具运行失败") from exc
            if result.returncode != 0 or not output.is_file():
                raise ReportBrowserError("PDF 合并失败")
            os.chmod(output, 0o600)
            merged.append(output)
        files = merged
        level += 1
    try:
        result = files[0].read_bytes()
    except OSError as exc:
        raise ReportBrowserError("无法读取生成的 PDF") from exc
    if not result.startswith(b"%PDF-"):
        raise ReportBrowserError("生成的 PDF 格式无效")
    return result


def render_report_pdf(html: list[str]) -> bytes:
    """Print one offline document per PDF page, preserving text and background."""
    batches = list(_page_batches(html))
    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError as exc:
        raise ReportBrowserError("本机未安装 Playwright") from exc
    if not _SCREENSHOT_SLOT.acquire(timeout=20):
        raise ReportBrowserError("报告渲染忙，请稍后重试")
    try:
        with tempfile.TemporaryDirectory(prefix="stronghold-report-pdf-") as temporary:
            directory = Path(temporary)
            files = []
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, chromium_sandbox=True, timeout=8000)
                try:
                    for batch in batches:
                        context = browser.new_context(
                            viewport={"width": REPORT_WIDTH, "height": 64}, device_scale_factor=2,
                            java_script_enabled=False, offline=True, service_workers="block",
                            locale="zh-CN", color_scheme="light", reduced_motion="reduce",
                        )
                        try:
                            context.route("**/*", lambda route: route.abort())
                            page = context.new_page()
                            page.emulate_media(media="screen")
                            for document in batch:
                                index = len(files) + 1
                                page.set_content(document, wait_until="load", timeout=6000)
                                width, height = page.evaluate("""() => [
                                    document.documentElement.scrollWidth,
                                    document.documentElement.scrollHeight
                                ]""")
                                if width > REPORT_WIDTH or height > REPORT_MAX_HEIGHT:
                                    reason = f"第 {index} 页尺寸 {width}×{height}，上限 {REPORT_WIDTH}×{REPORT_MAX_HEIGHT}"
                                    if width <= REPORT_WIDTH:
                                        raise ReportPageTooTall(reason)
                                    raise ReportBrowserError(reason)
                                # The 2px allowance covers CSS-to-PDF unit rounding without a blank page.
                                data = page.pdf(width=f"{REPORT_WIDTH}px", height=f"{height + 2}px",
                                                margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
                                                print_background=True, prefer_css_page_size=False)
                                if not data.startswith(b"%PDF-"):
                                    raise ReportBrowserError(f"第 {index} 页 PDF 格式无效")
                                path = directory / f"page-{index:08d}.pdf"
                                _write_private(path, data)
                                files.append(path)
                        finally:
                            context.close()
                finally:
                    browser.close()
            return _merge_pdf_files(files, directory)
    except PlaywrightError as exc:
        raise ReportBrowserError(f"本机 Chromium 未能生成 PDF，{str(exc).splitlines()[0][:240]}") from exc
    finally:
        _SCREENSHOT_SLOT.release()
