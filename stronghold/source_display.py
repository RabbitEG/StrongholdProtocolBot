"""Readable source labels that retain an HTTPS destination."""

from urllib.parse import parse_qs, unquote, urlsplit


def _page_label(path: str) -> str:
    try:
        name = unquote(path.rstrip("/").rsplit("/", 1)[-1], errors="strict")
    except UnicodeError:
        return ""
    name = " ".join("".join(char for char in name.replace("_", " ") if char.isprintable()).split())
    return name if len(name) <= 48 else name[:47] + "…"


def source_link(url: str) -> tuple[str, str] | None:
    """Return a short visible label and the original HTTPS URL."""
    if any(char.isspace() or not char.isprintable() for char in url) or "\\" in url:
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme != "https" or not host or parts.username is not None:
            return None
    except ValueError:
        return None

    revision = parse_qs(parts.query).get("oldid", [""])[0]
    if revision.isascii() and revision.isdecimal() and len(revision) <= 12:
        return f"{host} · 修订 {revision}", url

    page = _page_label(parts.path)
    return (f"{host} · {page}" if page else host), url
