# A stand in for a test runner. `needs_setup` fails unless `setup` ran before it in the same list.
FAKE_RUNNER = """
import sys
from pathlib import Path
tests = Path(sys.argv[1]).read_text().split()
cases = []
for number, test in enumerate(tests):
    head, _, name = test.rpartition("::")
    red = name == "needs_setup" and "t.py::setup" not in tests[:number]
    cases.append(f'<testcase classname="t" name="{name}">{"<failure/>" if red else ""}</testcase>')
Path(sys.argv[2]).write_text("<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>")
sys.exit(1 if "<failure/>" in "".join(cases) else 0)
"""
