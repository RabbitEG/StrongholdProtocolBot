from stronghold.report_html import _inline


def header_markup(title: str, metadata: str = "", *, avatar: bytes = b"") -> str:
    note = f'<p class="metadata">{_inline(metadata)}</p>' if metadata else ""
    terminal = '<span class="signal-terminal" aria-hidden="true"><span class="signal-screen"></span><span class="signal-dots"></span></span>'
    return (
        '<header><div class="window-bar"><div class="window-brand"><p class="report-brand-name">卫戍协议数值计算</p></div>'
        '<div class="window-identity"><p class="report-brand-credit">made by 光绫</p>'
        '<span class="window-pixels" aria-hidden="true"></span></div></div>'
        f'<div class="window-deck"><div class="window-title"><h1>{_inline(title)}</h1>{note}</div>{terminal}</div></header>'
    )
