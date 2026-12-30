"""One self-contained, data-free library UI release for the hub and offline Macs."""

import hashlib
import html
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def bundle(soulseek=False):
    root = Path(__file__).parent
    page = (root / "catalog.html").read_text()
    if soulseek:
        page = page.replace('<html lang="en">', '<html lang="en" data-soulseek>')
    for name in (
        "workspace",
        "tinykeys",
        "registry",
        "commands",
        "playlists",
        "history",
        "tree",
        "filters",
        "table",
        "studio",
        "spotify",
        "soulseek",
        "staging_model",
        "staging",
        "autofill",
    ):
        for suffix, tag, marker in (
            ("js", "script", f'<script src="/{name}.js"></script>'),
            ("css", "style", f'<link rel="stylesheet" href="/{name}.css">'),
        ):
            if name in ("staging_model", "tinykeys", "registry", "history") and suffix == "css":
                continue
            asset = (root / f"{name}.{suffix}").read_text()
            if page.count(marker) != 1 or f"</{tag}>" in asset:
                raise ValueError("Invalid UI release")
            page = page.replace(marker, f"<{tag}>{asset}</{tag}>")
    body = page.encode()
    return body, hashlib.sha256(body).hexdigest()


@lru_cache(maxsize=2)
def state_page(local=False):
    root = Path(__file__).parent
    page = (root / "state.html").read_text()
    if local:
        page = page.replace('<html lang="en">', '<html lang="en" data-local>')
    return (
        page.replace("/*styles*/", (root / "state.css").read_text())
        .replace(
            "/*logic*/",
            (root / "state.js").read_text() + "\n" + (root / "reconciliation.js").read_text(),
        )
        .encode()
    )


@lru_cache(maxsize=1)
def desktop(origin):
    marker = f'data-desktop="{html.escape(origin, quote=True)}"'
    return bundle(soulseek=True)[0].replace(b"<html ", f"<html {marker} ".encode(), 1)
