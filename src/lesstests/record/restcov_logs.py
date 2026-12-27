"""The log files RESTCov reads."""

import shutil
from collections.abc import Iterable
from pathlib import Path

from lesstests.api_traffic.request_response import Exchange
from lesstests.privacy import write_private


class RestCovLogFolder:
    """A folder of numbered `-request.txt` and `-response.txt` files, the log format RESTCov reads."""

    def __init__(self, folder: Path) -> None:
        """Point at the folder, which may not exist yet."""
        self.folder = folder

    def write(self, exchanges: Iterable[Exchange]) -> Path:
        """Write the exchanges, replacing whatever the folder held.

        Returns:
            The folder.
        """
        if self.folder.exists():
            shutil.rmtree(self.folder)
        self.folder.mkdir(parents=True)
        for number, exchange in enumerate(exchanges, start=1):
            write_private(self.folder / f"{number}-request.txt", exchange.request.to_restcov_text())
            write_private(self.folder / f"{number}-response.txt", exchange.response.to_restcov_text())
        return self.folder
