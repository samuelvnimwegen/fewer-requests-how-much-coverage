import shutil
import subprocess
from pathlib import Path

import pytest

import lesstests
from lesstests.record.proxy import Address
from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.watch import MARKS, SuiteJoin, Watch

# Only the callbacks and data the helper takes from Karate. No jar or package download.
HOOK = """
package com.intuit.karate;
import com.intuit.karate.core.ScenarioRuntime;

public interface RuntimeHook {
    boolean beforeScenario(ScenarioRuntime run);
    void afterScenario(ScenarioRuntime run);
}
"""

SCENARIO = """
package com.intuit.karate.core;
import java.util.List;
import java.util.Map;

public class ScenarioRuntime {
    public final ScenarioRuntime caller = this, scenario = this, result = this;
    public boolean dryRun;
    private final int line;

    public ScenarioRuntime(int line) { this.line = line; }
    public boolean isNone() { return line != 0; }
    public ScenarioRuntime getFeature() { return this; }
    public ScenarioRuntime getResource() { return this; }
    public String getRelativePath() { return "a & b.feature"; }
    public int getLine() { return line; }
    public String getName() { return System.getProperty("name" + line, ""); }
    public Map<String, Object> getExampleData() {
        String value = System.getProperty("row" + line);
        return value == null ? null : Map.of("name", value);
    }
    public boolean isFailed() { return line == 2; }
    public boolean isAborted() { return line == 3; }
    public boolean isSkipped() { return line == 2; }
    public ScenarioRuntime getResult() { return this; }
    public List<ScenarioRuntime> getStepResults() { return List.of(this); }
}
"""

RUNNER = """
package com.intuit.karate;
import com.intuit.karate.core.ScenarioRuntime;

public class Runner {
    private RuntimeHook hook;
    private int total, failed;
    private String mode;
    public static Runner path(String mode) {
        var runner = new Runner();
        runner.mode = mode;
        return runner;
    }
    public Runner hook(RuntimeHook hook) { this.hook = hook; return this; }
    public Runner outputHtmlReport(boolean output) { return this; }
    public Runner parallel(int threads) {
        if (threads != 1) throw new AssertionError();
        for (int line : new int[]{1, 2, 3}) {
            var run = new ScenarioRuntime(line);
            if (!hook.beforeScenario(run)) continue;
            total++;
            if (run.isFailed()) failed++;
            var inner = new ScenarioRuntime(0);
            if (!hook.beforeScenario(inner)) throw new AssertionError();
            hook.afterScenario(inner);
            hook.afterScenario(run);
        }
        if (mode.equals("extra")) total++;
        if (mode.equals("conflict")) failed++;
        return this;
    }
    public int getScenariosTotal() { return total; }
    public int getScenariosFailed() { return failed; }
    public int getFailCount() { return failed; }
}
"""


@pytest.fixture(scope="module")
def runner(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    if not shutil.which("javac") or not shutil.which("java"):
        pytest.skip("Needs a JDK")
    root = tmp_path_factory.mktemp("karate")
    sources = [Path(lesstests.__file__).parent / "support" / "KarateCases.java"]
    for name, code in [("RuntimeHook", HOOK), ("ScenarioRuntime", SCENARIO), ("Runner", RUNNER)]:
        path = root / f"{name}.java"
        path.write_text(code)
        sources.append(path)
    subprocess.run(["javac", "-d", root, *sources], check=True)
    return ["java", "-cp", str(root), "KarateCases"]


def test_only_top_level_scenarios_mark_the_control_port(tmp_path: Path, runner: list[str]) -> None:
    local = Address("127.0.0.1", 0)
    with Watch(local, local, tmp_path, control=0) as watch:
        result = subprocess.run([*runner, "features", str(watch.control_port)], check=False)
    assert result.returncode == 1
    assert [(mark.test, mark.outcome) for mark in SuiteJoin.read(tmp_path / MARKS).marks] == [
        ("a & b.feature#1", "passed"),
        ("a & b.feature#2", "failed"),
        ("a & b.feature#3", "skipped"),
    ]


def test_only_the_requested_cases_reach_repair(tmp_path: Path, runner: list[str]) -> None:
    report = tmp_path / "report.xml"
    selection = tmp_path / "pick.txt"
    ids = ["a & b.feature#1", "a & b.feature#3"]
    selection.write_text("\n".join(ids))
    subprocess.run([*runner, "features", selection, report], check=True)
    assert JUnitReport(report).red(ids, JUnitIds()) == {ids[1]}
    assert JUnitReport(report).red(["a & b.feature#2"], JUnitIds()) is None


@pytest.mark.parametrize(
    ("mode", "lines"),
    [
        ("features", []),
        ("features", [1, 1]),
        ("features", [4]),
        ("features", [2, 1]),
        ("extra", [1]),
        ("conflict", [1]),
    ],
)
def test_changed_or_ambiguous_runs_have_no_report(
    tmp_path: Path, runner: list[str], mode: str, lines: list[int]
) -> None:
    report = tmp_path / "report.xml"
    selection = tmp_path / "pick.txt"
    selection.write_text("".join(f"a & b.feature#{line}\n" for line in lines))
    result = subprocess.run([*runner, mode, selection, report], check=False)
    assert result.returncode != 0
    assert not report.exists()


def test_a_scenario_that_took_the_line_of_a_picked_one_gives_no_report(tmp_path: Path, runner: list[str]) -> None:
    """Requirement: An edited feature must not turn a pick into a green run of another scenario."""
    report, selection = tmp_path / "report.xml", tmp_path / "pick.txt"
    test = "a & b.feature#1 Add a pet {name=dog #1}"

    def run(ids: list[str], name: str = "Add  a\npet", row: str = "dog #1") -> int:
        report.unlink(missing_ok=True)
        selection.write_text("".join(f"{test}\n" for test in ids))
        command = [runner[0], f"-Dname1={name}", f"-Drow1={row}", *runner[1:], "features", selection, report]
        return subprocess.run(command, check=False).returncode

    assert run([test]) == 0
    assert JUnitReport(report).red([test], JUnitIds()) == set()
    assert run([test], name="Delete a pet") and not report.exists()
    assert run([test], row="cat") and not report.exists()
    assert run(["a & b.feature#1"]) == 0
    assert JUnitReport(report).red(["a & b.feature#1"], JUnitIds()) == set()
