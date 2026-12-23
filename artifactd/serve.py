"""Serving artifact HTML: inject the SDK script tag at serve time."""

from __future__ import annotations

import re

_SDK_TAG = '<script src="/sdk/artifacts.js" data-slug="{slug}"></script>'
_HEAD_RE = re.compile(rb"</head\s*>", re.IGNORECASE)
_BODY_RE = re.compile(rb"</body\s*>", re.IGNORECASE)


def inject_sdk(html: bytes, slug: str) -> bytes:
    """Insert the SDK script tag before </head> (or </body>, or append)."""
    tag = _SDK_TAG.format(slug=slug.replace('"', "")).encode("utf-8")
    m = _HEAD_RE.search(html)
    if m:
        return html[: m.start()] + tag + html[m.start():]
    m = _BODY_RE.search(html)
    if m:
        return html[: m.start()] + tag + html[m.start():]
    return html + tag


def error_page(title: str, message: str) -> bytes:
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{title}</title><style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#111;color:#eee;"
        "font:16px/1.5 system-ui,-apple-system,sans-serif;padding:24px}"
        "main{max-width:34rem}h1{font-size:1.3rem;margin:0 0 .5rem}p{margin:0;color:#aaa}"
        "</style></head><body><main><h1>" + title + "</h1><p>" + message + "</p></main></body></html>"
    ).encode("utf-8")


def interstitial_page(title: str, continue_url: str) -> bytes:
    """Personal-link page shown after redeeming a share link (SPEC §6.3)."""
    import html as _html

    t = _html.escape(title)
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{t}</title><style>"
        "*{box-sizing:border-box}"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#111;color:#eee;"
        "font:16px/1.6 system-ui,-apple-system,sans-serif;padding:24px}"
        "main{max-width:34rem;background:#1a1a1a;border:1px solid #333;border-radius:12px;padding:28px}"
        "h1{font-size:1.35rem;margin:0 0 .75rem}p{margin:0 0 1rem;color:#bbb}"
        "a.btn{display:inline-block;background:#6ea8fe;color:#0b1220;font-weight:600;text-decoration:none;"
        "padding:.65rem 1.1rem;border-radius:8px}"
        "</style></head><body><main>"
        f"<h1>{t}</h1>"
        "<p>This link is yours. Bookmark the next page &mdash; it's your personal link. "
        "Anyone who opens this share link gets their own separate data; yours stays yours.</p>"
        f"<a class=\"btn\" href=\"{_html.escape(continue_url)}\">Continue</a>"
        "</main></body></html>"
    ).encode("utf-8")
