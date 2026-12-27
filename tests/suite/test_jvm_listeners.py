import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.jvm import SUPPORT
from lesstests.suite.watch import SuiteJoin

pytestmark = pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")


# Small stand-ins for the frameworks. The real helper classes are compiled against them.
STUBS = {
    "org.testng.ISuite": "public interface ISuite {}",
    "org.testng.ISuiteListener": "public interface ISuiteListener { void onStart(ISuite s); void onFinish(ISuite s); }",
    "org.testng.ITestContext": "public interface ITestContext {}",
    "org.testng.ITestClass": "public record ITestClass(String getName) {}",
    "org.testng.ITestNGMethod": """public record ITestNGMethod(String getMethodName, String kind) {
        public ITestClass getTestClass() { return new ITestClass("lesstests.Run"); }
        public boolean isBeforeMethodConfiguration() { return kind.equals("before"); }
        public boolean isAfterMethodConfiguration() { return kind.equals("after"); }
    }""",
    "org.testng.IMethodInstance": "public record IMethodInstance(ITestNGMethod getMethod) {}",
    "org.testng.IInvokedMethod": "public record IInvokedMethod(ITestNGMethod getTestMethod) {}",
    "org.testng.ITestResult": """public record ITestResult(ITestNGMethod getMethod, boolean isSuccess,
                                                               boolean wasRetried) {
        public ITestClass getTestClass() { return getMethod.getTestClass(); }
    }""",
    "org.testng.IMethodInterceptor": """public interface IMethodInterceptor {
        java.util.List<IMethodInstance> intercept(java.util.List<IMethodInstance> methods, ITestContext context);
    }""",
    "org.testng.IInvokedMethodListener": """public interface IInvokedMethodListener {
        void beforeInvocation(IInvokedMethod m, ITestResult r);
        void afterInvocation(IInvokedMethod m, ITestResult r);
    }""",
    "org.testng.ITestListener": """public interface ITestListener {
        void onStart(ITestContext c); void onFinish(ITestContext c); void onTestStart(ITestResult r);
        void onTestSuccess(ITestResult r); void onTestSkipped(ITestResult r); void onTestFailure(ITestResult r);
        void onTestFailedButWithinSuccessPercentage(ITestResult r);
    }""",
    "io.restassured.config.SSLConfig": """public record SSLConfig(String text) {
        public static SSLConfig sslConfig() { return new SSLConfig(""); }
        public SSLConfig trustStore(java.io.File f, String p) { return new SSLConfig(f.getName() + " " + p); }
        public SSLConfig trustStoreType(String type) { return new SSLConfig(text + " " + type); }
    }""",
    "io.restassured.RestAssured": """import io.restassured.config.SSLConfig;
    public class RestAssured {
        public record Config(String text) { public Config sslConfig(SSLConfig s) { return new Config(s.text()); } }
        public static Config config = new Config("default");
        public static Config config() { return config; }
        public static void proxy(String host, int port) { System.out.print(host + ":" + port + " "); }
    }""",
    "lesstests.Proxied": """class Proxied {
        public static void main(String[] args) {
            new LesstestsProxyListener().onStart(null);
            System.out.print(io.restassured.RestAssured.config.text());
        }
    }""",
    # The calls come in the order of TestNG 7.12. It reports a test before its cleanup.
    "lesstests.Run": """
        import java.util.List;
        import org.testng.*;
        class Run {
            static final TestNGMarks marks = new TestNGMarks();
            static ITestNGMethod method(String name) { return new ITestNGMethod(name, "test"); }
            static void hook(String kind, boolean success) {
                var hook = new ITestNGMethod("hook", kind);
                var result = new ITestResult(hook, success, false);
                marks.beforeInvocation(new IInvokedMethod(hook), result);
                System.out.println(kind + " " + SuiteMark.now());
                marks.afterInvocation(new IInvokedMethod(hook), result);
            }
            static ITestResult start(String name, boolean success, boolean retried) {
                var result = new ITestResult(method(name), success, retried);
                var method = new IInvokedMethod(result.getMethod());
                marks.onTestStart(result);
                marks.beforeInvocation(method, result);
                marks.afterInvocation(method, result);
                return result;
            }
            public static void main(String[] args) {
                var methods = List.of(new IMethodInstance(method("copy")), new IMethodInstance(method("kept")));
                System.out.println(new TestNGMarks.Daily().intercept(methods, null).equals(methods.subList(1, 2)));
                marks.onStart(null);
                hook("before", true);
                marks.onTestSuccess(start("cleanup", true, false));
                hook("after", false);
                hook("before", true);
                marks.onTestFailure(start("rows", false, false));
                hook("after", true);
                marks.onTestSuccess(start("rows", true, false));
                marks.onTestSkipped(start("flaky", false, true));
                marks.onTestSuccess(start("flaky", true, false));
                marks.onTestSkipped(start("ignored", false, false));
                marks.onFinish(null);
            }
        }""",
    # Surefire 3.6 lists the methods in a dry run and runs a failed one again in a new TestNG run.
    "lesstests.Again": """
        import org.testng.*;
        class Again {
            static void run(boolean dry, String... tests) {
                if (dry) System.setProperty("testng.mode.dryrun", "true");
                else System.clearProperty("testng.mode.dryrun");
                var marks = new TestNGMarks();
                marks.onStart(null);
                for (String test : tests) {
                    boolean success = dry || !test.startsWith("!");
                    var method = new ITestNGMethod(test.replaceAll("\\\\W", ""), "test");
                    var result = new ITestResult(method, success, test.endsWith("?"));
                    marks.onTestStart(result);
                    if (success) marks.onTestSuccess(result);
                    else if (result.wasRetried()) marks.onTestSkipped(result);
                    else marks.onTestFailure(result);
                    var hook = new ITestNGMethod("hook", "after");
                    var cleaned = new ITestResult(hook, !test.endsWith("~"), false);
                    if (!dry) marks.afterInvocation(new IInvokedMethod(hook), cleaned);
                }
                marks.onFinish(null);
            }
            static void both(String... tests) {
                run(true, tests);
                run(false, tests);
            }
            public static void main(String[] args) {
                both("!rows", "rows", "steady", "!twice", "!hard?", "!hard", "cleanup~");
                both("cleanup", "rows", "rows", "!twice", "!hard?", "hard");
                both("twice");
                run(false, "steady", "rows");
            }
        }""",
}


@pytest.fixture(scope="module")
def classes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("listeners")
    paths = [SUPPORT / f"{name}.java" for name in ("SuiteMark", "TestNGMarks", "LesstestsProxyListener")]
    for name, source in STUBS.items():
        package, _, simple = name.rpartition(".")
        paths.append(folder / f"{simple}.java")
        paths[-1].write_text(f"package {package};\n{source}")
    subprocess.run(["javac", "-proc:none", "-d", folder, *paths], check=True)
    return folder


def test_testng_windows_hold_their_hooks_and_a_retry_replaces_its_first_attempt(classes: Path, tmp_path: Path) -> None:
    digest = hashlib.sha256((classes / "lesstests/Run.class").read_bytes()).hexdigest()
    rules = tmp_path / "rules"
    rules.write_text(f"lesstests.Run#copy\t{digest}\n")
    path = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(path), LESSTESTS_OMIT=str(rules))
    output = subprocess.check_output(["java", "-cp", classes, "lesstests.Run"], env=env, text=True)
    only_kept, *hooks = output.splitlines()
    assert only_kept == "true"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(row["test"].split("#")[1], row["row"], row["outcome"]) for row in rows] == [
        ("copy", "data", "omitted"),
        ("cleanup", "data", "failed"),
        ("rows", "data", "failed"),
        ("rows", "data", "failed"),
        ("flaky", "retry", "skipped"),
        ("flaky", "data", "passed"),
        ("ignored", "data", "skipped"),
    ]
    times = [int(line.split()[1]) for line in hooks]
    for row, before, after in ((rows[1], *times[:2]), (rows[2], *times[2:])):
        assert row["start_ns"] <= before < after <= row["end_ns"]


def test_testng_numbers_the_attempts_of_a_test_that_surefire_runs_again(classes: Path, tmp_path: Path) -> None:
    """Requirement: a dry run and an attempt that failed own no requests, and a second pass keeps its own."""
    path = tmp_path / "marks.jsonl"
    subprocess.run(
        ["java", "-cp", classes, "lesstests.Again"], env=dict(os.environ, LESSTESTS_MARKS=str(path)), check=True
    )
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(row["test"].split("#")[1], row["row"], row["outcome"], row.get("attempt", 0)) for row in rows] == [
        ("rows", "data", "failed", 0),
        ("rows", "data", "failed", 0),
        ("steady", "data", "passed", 0),
        ("twice", "data", "failed", 0),
        ("hard", "retry", "skipped", 0),
        ("hard", "data", "failed", 0),
        ("cleanup", "data", "failed", 0),
        ("cleanup", "data", "passed", 1),
        ("rows", "data", "passed", 1),
        ("rows", "data", "passed", 1),
        ("twice", "data", "failed", 1),
        ("hard", "retry", "skipped", 1),
        ("hard", "data", "passed", 1),
        ("twice", "data", "passed", 2),
        ("steady", "data", "passed", 0),
        ("rows", "data", "passed", 1),
    ]
    assert len({row["jvm"] for row in rows}) == 1
    subprocess.run(
        ["java", "-cp", classes, "lesstests.Again"], env=dict(os.environ, LESSTESTS_MARKS=str(path)), check=True
    )
    assert len({json.loads(line)["jvm"] for line in path.read_text().splitlines()}) == 2
    join = SuiteJoin.read(path)
    names = [test.split("#")[1] for test in join.again]
    assert names == ["rows", "twice", "hard", "cleanup"]


def test_restassured_uses_the_proxy_and_its_certificate_only_when_asked(classes: Path) -> None:
    proxy = ["-Dlesstests.proxy.host=localhost", "-Dlesstests.proxy.port=81"]
    store = ["-Dlesstests.truststore=run/ca.p12", "-Dlesstests.truststore.password=word"]
    for options, expected in (
        ([], "default"),
        (proxy, "localhost:81 default"),
        ([*proxy, *store], "localhost:81 ca.p12 word PKCS12"),
    ):
        command = ["java", *options, "-cp", classes, "lesstests.Proxied"]
        assert subprocess.check_output(command, text=True) == expected
