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


def test_both_entry_points_offer_the_same_client_choices_before_the_first_run() -> None:
    root = (ROOT / "README.md").read_text()
    docs = (DOCS / "README.md").read_text()
    for page in [root, docs]:
        assert "recorded traffic items" in page
        assert page.index("LESSTESTS_SOURCES=1") < page.index("## What do you use?")
    rows = [
        line for line in docs.split("## What do you use?")[1].split("\n## ")[0].splitlines() if line.startswith("|")
    ]
    assert rows == [
        line.replace("](docs/", "](")
        for line in root.split("## What do you use?")[1].split("\n## ")[0].splitlines()
        if line.startswith("|")
    ]
    for name in ["pytest", "javascript", "jvm", "postman", "php", "rails", "dotnet", "control", "fixed-address"]:
        assert any(f"]({name}.md" in line for line in rows)
    assert "--pest" in docs and "contributors.md" in docs


def test_start_pages_cover_supported_setups_and_guides_use_repair_exit_status() -> None:
    docs = (DOCS / "README.md").read_text()
    for name in [
        "Tornado",
        "phoenix.md",
        "robot.md",
        "behave.md",
        "Pest",
        "rust.md",
        "LESSTESTS_FETCH",
        "any-local",
        "--service",
        "containers.md",
        "fixed-address.md",
    ]:
        assert any(name in line for line in docs.splitlines() if line.startswith("|"))
    for guide in ["javascript", "jvm", "postman", "hurl", "karate"]:
        assert "sys.exit(not json.load" not in (DOCS / f"{guide}.md").read_text()


def test_start_rows_distinguish_runner_and_client_choices() -> None:
    rows = (DOCS / "README.md").read_text().splitlines()
    for name, option in [
        ("Vitest, Mocha or node:test", "--in-process"),
        ("Supertest with a URL", "--listen"),
        ("Minitest", "test/integration/"),
        ("RSpec", "--rspec"),
        ("NUnit", "--runner nunit --install"),
        ("MSTest", "--runner mstest --install"),
    ]:
        assert any(name in row and option in row for row in rows)
    guide = (DOCS / "dotnet.md").read_text()
    assert guide.index("#nunit-and-mstest") < guide.index("--install")
