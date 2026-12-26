import json
import re
import runpy
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

DOCS = Path(__file__).parents[2] / "docs"


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("docs") / "public"
    runpy.run_path(str(DOCS / "build.py"))["build"](out)
    return out


def pages(site: Path) -> Iterator[tuple[Path, str]]:
    for path in site.rglob("*.html"):
        yield path, path.read_text(encoding="utf-8")


def test_internal_links_and_anchors_resolve(site: Path) -> None:
    ids = {path: set(re.findall(r' id="([\w-]+)"', text)) for path, text in pages(site)}
    broken = []
    for path, text in pages(site):
        # Links inside code samples are escaped, so only real markup matches.
        for href in re.findall(r'<a [^>]*href="([^"]+)"', text):
            parts = urlsplit(href)
            if parts.scheme:
                continue
            target = (path.parent / parts.path).resolve() if parts.path else path.resolve()
            if not target.is_file() or (parts.fragment and parts.fragment not in ids[target]):
                broken.append((path.name, href))
    assert broken == []


def test_both_languages_cover_the_same_sections_and_search_finds_them(site: Path) -> None:
    index = {
        lang: json.loads((site / f"search-{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "ru")
    }
    urls = {row["url"] for row in index["en"]}
    assert {row["url"].removeprefix("ru/") for row in index["ru"]} == urls
    assert "mini-data.html#school21" in urls


def test_published_launch_vectors_hold_for_the_published_verifier() -> None:
    snippets = DOCS / "site" / "snippets"
    verify = runpy.run_path(str(snippets / "verify.py"))["verify_launch"]
    vectors = json.loads((snippets / "vectors.json").read_text(encoding="utf-8"))
    for case in vectors["cases"]:
        try:
            verify(case["data"], case["appId"], vectors["keys"], case["now"])
            result = "ok"
        except ValueError as error:
            result = str(error)
        assert result == case["expect"], case["name"]
