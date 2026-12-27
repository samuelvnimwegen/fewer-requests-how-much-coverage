import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"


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
