"""The solution overview (`docs/solution-overview.html`) served by the app, so it can be read
without the repository (spec §7).

The overview links to project files by relative path (the spec, README, prompts, eval
thresholds, workflows, ...). Those links are rewritten to `/overview/files/<path>`, and only the
files reachable that way are served: the files the overview links to, the images it embeds
(screenshots), and the files those Markdown pages link to in turn. Markdown is rendered (raw HTML
in it is not passed through); other text files are shown as plain text; images are sent as they
are. Anything else gets a 404.
"""

import html
import os
import posixpath
import re
from functools import cached_property
from pathlib import Path

from markdown_it import MarkdownIt

SITE_DIR = Path(os.environ.get("RAGAPP_SITE_DIR", "."))  # repository root (image: /app/site)
OVERVIEW = "docs/solution-overview.html"
PREFIX = "/overview/files/"
TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".json", ".py", ".toml", ".txt"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
HREF = re.compile(r'(href|src)="([^"]*)"')
ID_LINE = re.compile(r"^\s*- id: ([A-Za-z0-9_.-]+)\s*$")
EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|#|/)", re.IGNORECASE)


class Overview:
    def __init__(self, root: Path = SITE_DIR) -> None:
        self.root = root.resolve()
        self.markdown = MarkdownIt("commonmark", {"html": False}).enable("table")

    def available(self) -> bool:
        return (self.root / OVERVIEW).is_file()

    def page(self) -> str:
        """The overview, with its links to project files pointing at `/overview/files/`."""
        return self._rewrite((self.root / OVERVIEW).read_text(), OVERVIEW)

    def image(self, path: str) -> Path | None:
        """An image the overview embeds or links to, or None."""
        if path not in self.allowed or Path(path).suffix not in IMAGE_SUFFIXES:
            return None
        return self.root / path

    def file(self, path: str) -> str | None:
        """A linked project file as an HTML page, or None if it isn't one of them."""
        if path not in self.allowed or Path(path).suffix not in TEXT_SUFFIXES:
            return None
        text = (self.root / path).read_text()
        if path.endswith(".md"):
            body = self._rewrite(self.markdown.render(text), path)
            content = f'<article class="markdown">{body}</article>'
        else:
            content = f"<pre><code>{_anchored(text)}</code></pre>"
        return PAGE.format(title=html.escape(path), path=html.escape(path), content=content)

    @cached_property
    def allowed(self) -> frozenset[str]:
        """Files linked from the overview, then from those Markdown files (breadth first)."""
        found: set[str] = set()
        queue = [(OVERVIEW, (self.root / OVERVIEW).read_text())] if self.available() else []
        while queue:
            source, text = queue.pop(0)
            for href in [h for _, h in HREF.findall(text)] + _markdown_links(text):
                target = self._target(href, source)
                if target and target not in found:
                    found.add(target)
                    if target.endswith(".md"):
                        queue.append((target, (self.root / target).read_text()))
        return frozenset(found)

    def _target(self, href: str, source: str) -> str | None:
        """The repository path `href` points to from `source`, if it may be served."""
        href = html.unescape(href).split("#", 1)[0].split("?", 1)[0]
        if not href or EXTERNAL.match(href):
            return None
        path = posixpath.normpath(posixpath.join(posixpath.dirname(source), href))
        if path.startswith("..") or Path(path).suffix not in TEXT_SUFFIXES | IMAGE_SUFFIXES:
            return None
        full = (self.root / path).resolve()
        if not full.is_file() or not full.is_relative_to(self.root):
            return None
        return path

    def _rewrite(self, text: str, source: str) -> str:
        def swap(match: re.Match[str]) -> str:
            attribute, href = match.group(1), match.group(2)
            target = self._target(href, source)
            if target is None:
                return match.group(0)
            fragment = "#" + href.split("#", 1)[1] if "#" in href else ""
            return f'{attribute}="{PREFIX}{target}{fragment}"'

        return HREF.sub(swap, text)


def _anchored(text: str) -> str:
    """Escaped text with an anchor on each `- id: X` line (golden conversations), so the
    overview can link to `golden.v1.yaml#C01`."""
    lines = []
    for line in html.escape(text).splitlines():
        if match := ID_LINE.match(line):
            line = f'<span id="{match.group(1)}">{line}</span>'
        lines.append(line)
    return "\n".join(lines)


def _markdown_links(text: str) -> list[str]:
    return re.findall(r"\]\(([^)\s]+)\)", text)


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/doc.css">
</head>
<body>
<header class="doc-head">
  <a href="/overview">&larr; Solution overview</a>
  <span class="doc-path">{path}</span>
</header>
<main class="doc">{content}</main>
</body>
</html>
"""
