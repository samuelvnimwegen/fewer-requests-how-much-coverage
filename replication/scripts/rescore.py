"""Measure masked records and compare their item identities with the release."""

import hashlib
import importlib.util
import json
import sys
import tarfile
import tempfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from tool_source import ToolSource

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


ROOT = Path(__file__).resolve().parents[1]
PIN = "db317405ee48a8e8a33df814dd3d50bc5dbde469"


def imports(tool, path):
    """Load the external counter and the pinned scoring modules.

    Returns:
        The counter and scoring classes.
    """
    sys.path.insert(0, str(tool))
    from lesstests.coverage.values import ParameterValues

    from lesstests.coverage.restcov import RestCovReport
    from lesstests.http.exchange import Exchange
    from lesstests.record.recording import RestCovLogFolder

    spec = importlib.util.spec_from_file_location("public_restcov", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, RestCovReport, ParameterValues, Exchange, RestCovLogFolder


def items(record, api, base, path, modules):
    """Measure coverage from the saved exchanges of one record.

    Returns:
        The set of measured coverage items.
    """
    restcov, report, values, exchange, logs = modules
    exchanges = [exchange.from_dict(row) for row in record["exchanges"]]
    if not exchanges:
        return set()
    log = logs(path / "logs").write(exchanges)
    output = path / "measure"
    restcov.run_cli(SimpleNamespace(openapi=str(api), logs=str(log), out=str(output), base_path=base))
    coverage = report.read(output / "coverage.json")
    coverage.check()
    counter = values.load(api, base)
    result = set(map(tuple, coverage.items().to_list())) | set(map(tuple, counter.items(exchanges).to_list()))
    for ex in exchanges:
        request = ex.request
        op = counter._api.match(request.method, request.target)
        if not op or "xml" not in (request.headers.get("content-type") or "").lower():
            continue
        if not request.body.data.lstrip().startswith(b"<"):
            continue
        root = ElementTree.fromstring(request.body.data)
        for domain in counter._domains.get(op.name, []):
            if domain.location == "body":
                for node in root.findall(domain.name.replace(".", "/")):
                    for value in domain.values:
                        if node.text is not None and domain._same_text(value, node.text):
                            result.add(("parameter_value", domain.item(op.name, value).key))
    return result


def description_path(service):
    """Locate the exact saved API description for a service.

    Returns:
        The description path.

    Raises:
        SystemExit: If the description is missing or its hash differs.
    """
    sources = json.loads((ROOT / "provenance/descriptions.json").read_text())
    source = sources[service]
    path = ROOT.parent / "descriptions" / source["file"]
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
        raise SystemExit(f"Place the exact description at {path}. See replication/README.md.")
    return path


def compare(folder, roots, expected, modules, scratch):
    """Compare measured and expected items for each recorded test.

    Returns:
        The tests with missing or added items.
    """
    differences = []
    for suite, info in roots.items():
        records = json.loads((folder / f"{info['folder']}.json").read_text())
        spec = description_path(info["folder"].split("_", 1)[0])
        dictionary = [None, *(tuple(row) for row in info["items"][1:])]
        assert set(records) == set(expected[suite]["tests"])
        for test, record in records.items():
            reference = expected[suite]["tests"][test]
            assert reference["requests"] == len(record["exchanges"])
            assert reference["outcome"] == record["outcome"]
            want = {dictionary[index] for _, index in reference["items"]}
            got = items(record, spec, info["base"], scratch, modules)
            if got != want:
                differences.append((suite, test, sorted(want.difference(got)), sorted(got.difference(want))))
    return differences


def checked_imports(tool):
    """Load verified RESTCov and the pinned measurement code.

    Returns:
        The counter and scoring classes.

    Raises:
        SystemExit: If RESTCov is missing or its hash differs.
    """
    checksum = (ROOT / "provenance/RESTCOV.txt").read_text().split()[1]
    if not tool.is_file():
        raise SystemExit(f"RESTCov file not found at {tool}. See replication/README.md.")
    if hashlib.sha256(tool.read_bytes()).hexdigest() != checksum:
        raise SystemExit(f"Use RESTCov from commit {PIN}")
    return imports(ToolSource.load(ToolSource.MEASURER), tool)


def unpack_json(archive, directory):
    """Unpack the regular JSON files in a recording archive.

    Raises:
        SystemExit: If the archive is missing.
        ValueError: If the archive contains an unexpected member.
    """
    if not archive.is_file():
        raise SystemExit(f"Recording archive not found at {archive}. See replication/README.md.")
    with tarfile.open(archive, "r:gz") as packed:
        for member in packed.getmembers():
            if not member.isfile() or Path(member.name).name != member.name or not member.name.endswith(".json"):
                raise ValueError("Unexpected archive member")
            with packed.extractfile(member) as payload:
                (directory / member.name).write_bytes(payload.read())


def main():
    """Check every recorded test against its saved item set.

    Raises:
        SystemExit: If the inputs are missing or item identities differ.
    """
    if len(sys.argv) != 3:
        raise SystemExit("Use python scripts/rescore.py RECORDINGS_ARCHIVE RESTCOV_SCRIPT")
    archive, tool = map(Path, sys.argv[1:])
    modules = checked_imports(tool)
    expected = json.loads((ROOT / "data/coverage.json").read_text())
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        unpack_json(archive, scratch)
        roots = json.loads((scratch / "index.json").read_text())
        differences = compare(scratch, roots, expected, modules, scratch)
    for suite, test, missing, added in differences:
        print(suite, test, "missing", missing, "added", added)
    if differences:
        raise SystemExit(f"Item identity gate failed for {len(differences)} tests")
    count = sum(len(s["tests"]) for s in expected.values())
    print(f"All eight criteria match for {count} tests across {len(roots)} suites")


if __name__ == "__main__":
    main()
