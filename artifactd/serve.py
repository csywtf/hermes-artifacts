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


def personal_page(title: str, personal_url: str) -> bytes:
    """Personal-link page shown after opening a share link (SPEC §6.3).

    Displays the visitor's own /s/<token> URL with a copy button and a Continue
    button. No cookie is set here; the personal URL is the credential.
    """
    import html as _html

    t = _html.escape(title)
    u = _html.escape(personal_url)
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{t}</title><style>"
        "*{box-sizing:border-box}"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#111;color:#eee;"
        "font:16px/1.6 system-ui,-apple-system,sans-serif;padding:24px}"
        "main{max-width:36rem;background:#1a1a1a;border:1px solid #333;border-radius:12px;padding:28px}"
        "h1{font-size:1.35rem;margin:0 0 .75rem}p{margin:0 0 1rem;color:#bbb}"
        ".url{background:#111;border:1px solid #333;border-radius:8px;padding:.7rem .85rem;"
        "font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.85rem;word-break:break-all;color:#eee}"
        ".row{display:flex;gap:.6rem;flex-wrap:wrap;margin-top:1rem}"
        "a.btn,button{display:inline-block;font:600 .9rem/1 system-ui,-apple-system,sans-serif;"
        "text-decoration:none;padding:.7rem 1.05rem;border-radius:8px;border:1px solid #333;"
        "background:#222;color:#eee;cursor:pointer}"
        "a.btn{background:#6ea8fe;color:#0b1220;border-color:transparent}"
        "</style></head><body><main>"
        "<h1>Your personal link is ready</h1>"
        f"<p>Open this link to see <strong>{t}</strong>. It's yours — bookmark it or open it on your other devices. Anyone else who opens the share link gets a different link.</p>"
        f"<div class=\"url\"><code id=\"u\">{u}</code></div>"
        "<div class=\"row\">"
        "<button id=\"copy\" type=\"button\">Copy link</button>"
        f"<a class=\"btn\" href=\"{u}\">Continue &rarr;</a>"
        "</div>"
        "<script>"
        "(function(){var b=document.getElementById('copy'),c=document.getElementById('u');"
        "function done(){b.textContent='Copied';setTimeout(function(){b.textContent='Copy link'},1600)}"
        "b.addEventListener('click',function(){var t=c.textContent;"
        "if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(t).then(done,sel)}else{sel()}"
        "function sel(){var r=document.createRange();r.selectNodeContents(c);var s=window.getSelection();s.removeAllRanges();s.addRange(r);"
        "try{document.execCommand('copy');done()}catch(e){}}});})();"
        "</script>"
        "</main></body></html>"
    ).encode("utf-8")
