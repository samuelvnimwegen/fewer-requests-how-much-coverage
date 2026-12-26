"""Select generated pytest cases by their full ids after collection."""

from pathlib import Path
from typing import Any

import pytest

OPTION = "--lesstests-file"


def pytest_addoption(parser: Any) -> None:
    """Declare the ordered test list used by repair."""
    parser.addoption(OPTION, help="run these exact pytest node ids in file order after collection")


def pytest_configure(config: Any) -> None:
    """Load the selected ids before discovery starts.

    Raises:
        UsageError: If the list is unavailable, empty, ambiguous or requested on parallel workers.
    """
    path = config.getoption(OPTION)
    if not path or config.getoption("numprocesses", default=0) or config.getoption("dist", default="no") != "no":
        raise pytest.UsageError(f"Give {OPTION} a list of test ids and run serially.")
    try:
        ids = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        raise pytest.UsageError(f"Cannot read {OPTION}: {error}") from error
    if not ids or any(not test.strip() for test in ids) or len(set(ids)) != len(ids):
        raise pytest.UsageError(f"Give {OPTION} a nonempty list of unique test ids.")
    config.pluginmanager.register(Selection(ids))


class Selection:
    """Select generated items only after the runner has assigned their ids."""

    def __init__(self, ids: list[str]) -> None:
        """Keep the original order of the requested list."""
        self.ids = ids

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: Any, items: list[Any]) -> None:
        """Require exactly one collected case for every requested id.

        Raises:
            UsageError: If any requested id is missing or repeated.
        """
        wanted = set(self.ids)
        found = {}
        omitted = []
        for item in items:
            if item.nodeid not in wanted:
                omitted.append(item)
            elif item.nodeid in found:
                raise pytest.UsageError(f"An id in {OPTION} was collected twice. Use unique names.")
            else:
                found[item.nodeid] = item
        if wanted != found.keys():
            raise pytest.UsageError(f"Could not collect every id in {OPTION}. Use the original suite and options.")
        items[:] = [found[test] for test in self.ids]
        config.hook.pytest_deselected(items=omitted)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_finish(self, session: Any) -> None:
        """Check the final order after filters and other plugins.

        Raises:
            UsageError: If another hook changed the list.
        """
        if [item.nodeid for item in session.items] != self.ids:
            raise pytest.UsageError(f"The final collection does not match {OPTION}. Check other pytest plugins.")
