import xml.etree.ElementTree as ElementTree
from pathlib import Path

from lesstests.coverage.jacoco import JaCoCo


class FakeJaCoCo(JaCoCo):
    """Counts with sets in place of the helper. Each dump file holds one covered item per line, like `line:Pet:3`."""

    calls: list[str]
    report_xml: str

    def __init__(self, folder: Path, report: str = "") -> None:
        super().__init__(folder)
        object.__setattr__(self, "calls", [])
        object.__setattr__(self, "report_xml", report)

    def dump(self, port: int, path: Path) -> None:
        self.calls.append(f"dump {port} {path.name}")

    def report(self, files: list[Path], classes: list[Path], xml: Path) -> ElementTree.Element:
        return ElementTree.fromstring(self.report_xml)

    def count(self, job: Path, out: Path) -> None:
        idle: set[str] = set()
        groups: list[tuple[str, bool, bool, set[str]]] = []
        for line in job.read_text().splitlines():
            parts = line.split("\t")
            if parts[0] == "idle":
                idle = set(Path(parts[1]).read_text().split())
            elif parts[0] == "group":
                groups.append((parts[1], parts[2] == "1", parts[3] == "1", set()))
            elif parts[0] == "exec":
                groups[-1][3].update(Path(parts[1]).read_text().split())
        lines = []
        for name, masked, methods, items in groups:
            items = items - idle if masked else items
            counts = [sum(item.startswith(kind) for item in items) for kind in ("line", "branch", "method")]
            lines.append("\t".join(["group", name, *(f"{count}\t100" for count in counts)]))
            if methods:
                lines += [f"method\t{name}\t{item.split(':', 1)[1]}" for item in sorted(items) if item[0] == "m"]
        out.write_text("\n".join(lines) + "\n")
