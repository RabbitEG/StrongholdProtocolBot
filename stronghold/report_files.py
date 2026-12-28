"""Submit one generated report to the configured group through OneBot."""

from __future__ import annotations

import base64
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from io import BytesIO
import os
import re
import unicodedata
from pathlib import Path
import tempfile

from PIL import Image

from .settings import CONFIG_PATH


def images_to_pdf(pages: list[bytes]) -> bytes:
    """Reuse cached short pages if QQ explicitly rejects their image message."""
    with ExitStack() as stack:
        images = []
        for data in pages:
            with Image.open(BytesIO(data), formats=["PNG"]) as source:
                images.append(stack.enter_context(source.convert("RGB")))
        output = BytesIO()
        images[0].save(output, "PDF", resolution=192, quality=95, subsampling=0,
                       save_all=True, append_images=images[1:])
        return output.getvalue()


def pdf_name(digest: str, ticket=None, *, title: str | None = None) -> str:
    if title is not None:
        # Keep the task identity at the end so equal titles and explicit resends have distinct receipts.
        suffix = ""
        if ticket:
            edition = f"-{ticket.generation}" if ticket.generation > 1 else ""
            suffix = f" · T{ticket.id}{edition}"
        text = re.sub(r"(?i)https?://\S+|\[CQ:[^\]]*\]|(?<!\d)\d{7,}(?!\d)", " ", title)
        text = "".join(" " if unicodedata.category(c).startswith("C") or c in '<>:"/\\|?*' else c for c in text)
        text = " ".join(text.split()).strip(" .")
        text = re.sub(r"(?i)(?:\.pdf)+$", "", text).rstrip(" .")
        text = text.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .")
        if not text or re.fullmatch(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", text):
            text = "卫戍协议数值回复"
        return f"{text}{suffix}.pdf"
    # Manifests archived before title-based names must still match their original uploads.
    task = f"T{ticket.id}-{ticket.generation}-" if ticket else ""
    return f"卫戍协议-{task}{digest[:12]}.pdf"


@contextmanager
def _upload_source(data: bytes):
    if not data.startswith(b"%PDF-"):
        raise ValueError("报告文件不是 PDF")
    bridge_data = CONFIG_PATH.parent / ".luckylillia" / "bin" / "llbot" / "data"
    if os.getenv("LUCKYLILLIA_CONTAINER_IMAGE", "").strip() and bridge_data.is_dir():
        # bridge-start mounts this directory read-write. Avoid putting a large PDF in OneBot JSON.
        directory = bridge_data / "report-uploads"
        directory.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".pdf") as tmp:
            tmp.write(data)
            tmp.flush()
            yield "/llbot/data/report-uploads/" + Path(tmp.name).name
    else:
        yield "base64://" + base64.b64encode(data).decode("ascii")


async def upload_pdf(group_action, data: bytes, exchange_id, *, ticket=None, title=None):
    name = pdf_name(sha256(data).hexdigest(), ticket, title=title)
    with _upload_source(data) as source:
        return await group_action("upload_group_file", {"file": source, "name": name},
                                  exchange_id=exchange_id, timeout=120)
