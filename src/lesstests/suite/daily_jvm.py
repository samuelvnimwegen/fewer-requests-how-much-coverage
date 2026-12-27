"""Apply a daily plan at method discovery, then check the results across forks."""

import os
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file
from lesstests.repair.runner import CommandRunner
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.jvm import SERIAL, Listener
from lesstests.suite.jvm_files import JvmFiles
from lesstests.suite.plugin.lesstests_marks import LogStatus


class DailyJvm:
    """Run the project's build with a fresh listener and private result files."""

    def __init__(self, path: Path, runner: str) -> None:
        """Load the plan and prepare the framework listener.

        Raises:
            ValueError: If a test id cannot be passed to the JVM filter.
        """
        self.plan = DailyPlan(path)
        self.rotation = self.plan.rotate()
        self.listener = Listener(runner)
        if any(test.count("#") != 1 or any(c in test for c in "\t\r\n/\\") for test in self.plan.sources):
            raise ValueError("Expected JVM test ids of the form Class#method.")

    def run(self, command: list[str], classpath: str | None) -> int:
        """Compile and run the listener without changing the project's build files.

        Returns:
            The build status or one if a covering test did not pass.

        Raises:
            ValueError: For an unsupported build tool.
        """
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            marks, rules = folder / "marks.jsonl", folder / "rules"
            match Path(command[0]).name:
                case "mvn" | "mvnw":
                    flags = [*SERIAL, f"-Dmaven.test.additionalClasspath={folder / 'lesstests.jar'}"]
                case "gradle" | "gradlew":
                    flags = ["-I", str(folder / "lesstests.gradle"), "--rerun-tasks"]
                case _:
                    raise ValueError("Use mvn, mvnw, gradle or gradlew.")
            self.listener.build(folder, classpath, daily=True)
            with private_file(rules) as file:
                # The listener reads the files that are no test from a line without a test.
                if self.plan.opened:
                    print("", *(part for item in self.plan.opened.items() for part in item), sep="\t", file=file)
                for test, owners in self.plan.dropped.items():
                    fields = [f"{name}\t{self.plan.sources[name]}" for name in [test, *owners]]
                    print("\t".join(fields), file=file)
            env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_OMIT=str(rules), LESSTESTS_SOURCES="1")
            env.pop("LESSTESTS_TESTS", None)
            env.pop("LESSTESTS_REPORTS", None)
            env.pop("LESSTESTS_JAR", None)
            process = subprocess.Popen([*command, *flags], env=env, start_new_session=True)
            CommandRunner.wait(process)
            status = process.returncode
            checked = self._check(marks)
            return (status if status >= 0 else 128 - status) or checked

    def _check(self, marks: Path) -> int:
        outcomes: dict[str, set[str]] = {}
        changed = set()
        edited = dict[str, str]()
        if marks.is_file():
            for row in LogStatus.rows(marks):
                if "error" in row:
                    raise ValueError(row["error"])
                if "changed" in row:
                    folder, _, file = row["changed"].removeprefix(JvmFiles.PREFIX).partition("//")
                    edited[folder] = file
                    continue
                test = row["test"]
                outcomes.setdefault(test, set()).add(row["outcome"])
                if not row.get("source") or row["source"] != self.plan.sources.get(test):
                    changed.add(test)
        for folder, file in edited.items():
            reason = f"{file.replace('//', '/')} changed" if file else "the plan does not hold this folder"
            print(f"All tests in {folder or 'the test folder'} run, since {reason}.")
            if any(module.written(file) for module in JvmFiles.modules([JvmFiles.PREFIX + folder], Path.cwd())):
                print(
                    f"The build itself writes {file}. If it changes in every build, for example by the build time, "
                    "no test can stay out. Give it a fixed value in test builds and make the plan again."
                )
        # JUnit can discover the same test several times before execution.
        omitted = {test for test, results in outcomes.items() if results == {"omitted"}}
        ran = sum(bool({"passed", "failed"} & results) for results in outcomes.values())
        hours = max(0, int(time.time()) - self.plan.recorded) // 3600
        print(
            f"lesstests: {ran} ran, {len(omitted)} left out, {len(changed)} new or changed, "
            f"recording {hours // 24}d {hours % 24}h old"
        )
        if self.rotation:
            same = outcomes.keys() - changed
            print(self.rotation.summary(sum(t in same and same.issuperset(o) for t, o in self.plan.due.items())))
        if not outcomes:
            print("No methods reported. Check the listener and build options.")
            return 1
        for test in omitted:
            for owner in self.plan.dropped[test]:
                if owner in changed or outcomes.get(owner) != {"passed"}:
                    print(f"A covering test did not pass unchanged: {owner}. Run the full suite.")
                    return 1
        return 0
