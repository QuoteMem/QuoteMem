"""Turn the published GitHub release on stdin into the homepage's release JSON."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

SUMMARY_LIMIT = 280
_OMIT = {"head", "script", "style", "template", "details", "svg"}
_BLOCK = {"br", "div", "li", "p", "ul", "ol", "section"}
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
         "param", "source", "track", "wbr"}
_FENCED_CODE = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[ \t]*$|\Z)", re.M | re.S)


class _VisibleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.omitted: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        hidden = any(
            key == "hidden" or (key, value) == ("aria-hidden", "true") for key, value in attrs
        )
        if tag not in _VOID and (self.omitted or tag in _OMIT or hidden):
            self.omitted.append(tag)
        elif not self.omitted and tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.omitted and self.omitted[-1] == tag:
            self.omitted.pop()
        elif not self.omitted and tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.omitted:
            self.parts.append(data)


def _first_section(body: str) -> str:
    parser = _VisibleText()
    parser.feed(_FENCED_CODE.sub("", body.replace("\r\n", "\n")))
    parser.close()
    text = "".join(parser.parts)
    # Treat both ATX and Setext Markdown headings as section boundaries.
    text = re.sub(r"^([^\n]+)\n {0,3}(?:=+|-+)[ \t]*$", r"# \1", text, flags=re.M)
    for section in re.split(r"^ {0,3}#{1,6}(?:[ \t]+[^\n]*)?$", text, flags=re.M):
        section = re.sub(r"!\[[^\]\n]*\]\([^\n)]*\)", "", section)
        section = re.sub(r"\[([^\]\n]+)\]\([^\n)]*\)", r"\1", section)
        section = re.sub(r"^ {0,3}(?:[-*+]|\d+[.)])[ \t]+", "", section, flags=re.M)
        section = re.sub(r"(`+|\*\*?|__|~~)([^\n]+?)\1", r"\2", section)
        summary = " ".join(section.replace("<", "").replace(">", "").split())
        if len(summary) > SUMMARY_LIMIT:
            return summary[: SUMMARY_LIMIT - 1].rstrip() + "…"
        if summary:
            return summary
    return ""


def release_metadata(release: dict[str, Any], repository: str) -> dict[str, str]:
    """Select the stable release tag, UTC publication date, URL and bounded summary."""
    version = release["tag_name"]
    url = release["html_url"]
    published = datetime.fromisoformat(release["published_at"])
    if (release["draft"] is not False or release["prerelease"] is not False
            or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", version)
            or url.lower() != f"https://github.com/{repository}/releases/tag/{version}".lower()
            or published.utcoffset() is None):
        raise ValueError("expected a published version of this repository")
    return {"version": version, "date": published.astimezone(UTC).date().isoformat(), "url": url,
            "summary": _first_section(release.get("body") or "")}


if __name__ == "__main__":
    try:
        print(json.dumps(release_metadata(json.load(sys.stdin), os.environ["GITHUB_REPOSITORY"])))
    except (AttributeError, KeyError, TypeError, ValueError):
        sys.exit("Could not read the latest published release.")
