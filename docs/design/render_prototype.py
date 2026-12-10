from pathlib import Path
from unittest.mock import patch

from fixtures import document_fixtures
from prototype_head import header_markup
from PIL import Image
from stronghold.report_browser import render_report_pages


root = Path(__file__).resolve().parent
output = root.parents[1] / "data" / "render-preview"
destination = output / "prototype"
phone = output / "phone"
destination.mkdir(parents=True, exist_ok=True)
phone.mkdir(parents=True, exist_ok=True)
css = (root / "theme.css").read_text(encoding="utf-8")
with (
    patch("stronghold.report_html.TERMINAL_STYLE", css),
    patch("stronghold.help_html.TERMINAL_STYLE", css),
    patch("stronghold.report_html._header_markup", header_markup),
    patch("stronghold.help_html._header_markup", header_markup),
):
    for name, pages in document_fixtures():
        for index, (html, png) in enumerate(zip(pages, render_report_pages(pages), strict=True), 1):
            filename = f"{name}-{index}"
            image_path = destination / f"{filename}.png"
            image_path.write_bytes(png)
            (destination / f"{filename}.html").write_text(html, encoding="utf-8")
            with Image.open(image_path) as image:
                size = (390, round(image.height * 390 / image.width))
                image.resize(size, Image.Resampling.LANCZOS).save(phone / f"{filename}.png")
                print(f"{filename}: {image.width} × {image.height}px, phone {size[1]}px, {len(png):,} B")
