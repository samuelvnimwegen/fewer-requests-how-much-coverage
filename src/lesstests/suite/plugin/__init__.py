"""Load with pytest's `-p lesstests.suite.plugin` in an environment with lesstests installed."""

from .lesstests_marks import pytest_addoption, pytest_configure, pytest_load_initial_conftests

__all__ = ["pytest_addoption", "pytest_configure", "pytest_load_initial_conftests"]
