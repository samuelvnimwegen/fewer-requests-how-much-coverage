import json
from pathlib import Path

from lesstests.suite.watch import SuiteJoin


class RequestOwners:
    """Shows which test a join gives a request at a time."""

    @staticmethod
    def at(join: SuiteJoin, folder: Path, *times: int) -> list[str | None]:
        """Join one answered request per time.

        Returns:
            The owning test per time, or None for a request without one.
        """
        path = folder / "owner-exchanges.jsonl"
        fields = {"method": "GET", "status": 200, "request_body": "", "answer_body": ""}
        path.write_text("".join(json.dumps({**fields, "ns": ns, "target": f"/{ns}"}) + "\n" for ns in times))
        recording = join.recording(path)
        owners = {call.target: call.test for call in recording.calls}
        found = [owners.get(f"/{ns}") for ns in times]
        assert recording.unowned == found.count(None)
        return found
