"""The pytest hook. It tells lesstests when a test starts and ends, and runs only the asked tests.

This file runs in the environment of the suite, so it uses the standard library and pytest only.
"""

import os
from http.client import HTTPConnection
from pathlib import Path

import pytest

CONTROL = os.environ.get("LESSTESTS_CONTROL", "").removeprefix("http://")
ONLY = os.environ.get("LESSTESTS_ONLY")
_outcomes = {}


def _tell(event, name):
    # A reset can run inside this call, so there is no timeout.
    connection = HTTPConnection(CONTROL)
    connection.request("POST", f"/{event}", name.encode())
    answer = connection.getresponse()
    reason = answer.read().decode()
    connection.close()
    if answer.status != 204:
        pytest.exit(f"lesstests: {reason}", returncode=3)


def pytest_configure(config):
    """Refuse a parallel run, and run on after a red test, because `-x` would hide every test behind it."""
    if CONTROL:
        config.option.maxfail = 0
        if getattr(config.option, "numprocesses", None):
            raise pytest.UsageError("lesstests needs the tests one at a time. Add -n 0 to the pytest command.")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    """Open the test before its fixtures and close it after them."""
    if not CONTROL:
        yield
        return
    _outcomes.pop(item.nodeid, None)
    _tell("start", item.nodeid)
    yield
    _tell(_outcomes.get(item.nodeid, "failed"), item.nodeid)


def pytest_runtest_logreport(report):
    """Keep the outcome. A setup or teardown error makes a test red, an expected failure keeps it green."""
    before = _outcomes.get(report.nodeid)
    expected_failure = hasattr(report, "wasxfail")
    if report.failed or before == "failed":
        _outcomes[report.nodeid] = "failed"
    elif report.skipped and not expected_failure:
        _outcomes[report.nodeid] = "skipped"
    elif report.when == "call" or expected_failure:
        _outcomes[report.nodeid] = "passed"


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    """Leave out every test that is not in the list of `LESSTESTS_ONLY`."""
    if not ONLY:
        return
    wanted = set(Path(ONLY).read_text(encoding="utf-8").splitlines())
    dropped = [item for item in items if item.nodeid not in wanted]
    items[:] = [item for item in items if item.nodeid in wanted]
    config.hook.pytest_deselected(items=dropped)
