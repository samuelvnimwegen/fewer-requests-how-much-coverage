import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"


@pytest.mark.parametrize("page", ["javascript.md", "jvm.md"])
def test_runner_guides_are_linked_from_the_recording_and_daily_instructions(page: str) -> None:
    for source in ["any-suite.md", "daily.md", "commands.md"]:
        assert f"]({page}" in (DOCS / source).read_text()
    text = (DOCS / page).read_text()
    assert "lesstests join" in text
    assert "lesstests reduce" in text
    assert "lesstests repair" in text
    assert "LESSTESTS_SOURCES=1" in text


def test_local_guide_links_still_resolve_after_moving_sections() -> None:
    for page in [ROOT / "README.md", *DOCS.glob("*.md")]:
        for link in re.findall(r"\]\(([^ )]+)\)", page.read_text()):
            path, _, anchor = link.partition("#")
            if ":" in path or (path and not path.endswith(".md")):
                continue
            target = page.parent / path if path else page
            assert target.is_file(), (page, link)
            if anchor:
                headings = re.findall(r"^#+ (.+)$", target.read_text(), re.MULTILINE)
                assert anchor in {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}, (page, link)
