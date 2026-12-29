"""Tests for the release metadata and the two static homepage entry points."""

from __future__ import annotations

import unittest
from pathlib import Path

from pages_release import SUMMARY_LIMIT, release_metadata

SITE = Path(__file__).resolve().parents[2] / "site"
REPOSITORY = "QuoteMem/QuoteMem"
RELEASE = {
    "tag_name": "v1.2.3",
    "html_url": f"https://github.com/{REPOSITORY}/releases/tag/v1.2.3",
    "published_at": "2025-03-02T00:05:00Z",
    "draft": False,
    "prerelease": False,
}


class ReleaseMetadata(unittest.TestCase):
    def test_only_visible_plain_text_from_the_first_section(self) -> None:
        body = (
            "# Release notes\r\n\r\n## Highlights\r\n"
            "- **Improved** [setup](https://example.org) &amp; added <em>themes</em>.\r\n"
            "<!-- omitted comment -->\r\n"
            "<div hidden><div>omitted nested text</div>omitted hidden text</div>\r\n"
            "<script>omitted script</script>\r\n"
            "```\r\n# omitted code\r\n```\r\n"
            "## Later\r\nDetails are omitted.\r\n"
        )
        self.assertEqual(
            release_metadata({**RELEASE, "body": body}, REPOSITORY),
            {
                "version": "v1.2.3",
                "date": "2025-03-02",
                "url": RELEASE["html_url"],
                "summary": "Improved setup & added themes.",
            },
        )

    def test_unheaded_body_is_capped_and_body_may_be_empty(self) -> None:
        result = release_metadata({**RELEASE, "body": "word " * SUMMARY_LIMIT}, REPOSITORY)
        self.assertLessEqual(len(result["summary"]), SUMMARY_LIMIT)
        self.assertTrue(result["summary"].endswith("…"))
        self.assertEqual(release_metadata({**RELEASE, "body": None}, REPOSITORY)["summary"], "")

    def test_rejects_drafts_prereleases_and_urls_outside_this_repository(self) -> None:
        refused = (("draft", True), ("prerelease", True), ("html_url", "https://example.org"))
        for field, value in refused:
            with self.subTest(field=field), self.assertRaises(ValueError):
                release_metadata({**RELEASE, field: value}, REPOSITORY)


class Homepage(unittest.TestCase):
    def test_both_entry_points_opt_in_to_the_same_origin_script_and_data(self) -> None:
        for path, prefix in (("index.html", ""), ("zh/index.html", "../")):
            with self.subTest(path=path):
                page = (SITE / path).read_text(encoding="utf-8")
                data = prefix or "./"
                self.assertIn(f'data-release="{data}release.json" hidden', page)
                self.assertIn(f'<script src="{prefix}assets/site.js" defer>', page)
                self.assertEqual((SITE / path).parent.joinpath(data, "release.json").resolve(),
                                 SITE / "release.json")

    def test_release_rendering_uses_text_and_fails_closed(self) -> None:
        script = (SITE / "assets/site.js").read_text(encoding="utf-8")
        self.assertIn('mode: "same-origin"', script)
        self.assertIn("if (!response.ok) return;", script)
        self.assertIn('querySelector("strong").textContent = version;', script)
        self.assertNotIn("innerHTML", script)
        self.assertLess(script.index("textContent = version"), script.index("block.hidden = false"))
