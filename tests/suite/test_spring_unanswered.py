import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.jvm import SUPPORT
from lesstests.suite.watch import SuiteJoin


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_mockmvc_dispatch_without_a_result_counts_once(tmp_path: Path) -> None:
    harness = tmp_path / "Dispatch.java"
    harness.write_text("""
package lesstests;

public class Dispatch {
    public Object getRequest() { return this; }
    public Object getResponse() { return this; }
    public String getMethod() { return "POST"; }
    public String getRequestURI() { return "/pets"; }
    public String getQueryString() { return null; }
    public int getStatus() { return 201; }
    public byte[] getContentAsByteArray() { return new byte[]{1, 2}; }
    public boolean isAsyncStarted() { return false; }

    public static void main(String[] args) {
        SuiteMark mark = new SuiteMark();
        mark.test = "Api#test";
        SpringCalls.startMvc(new Dispatch());
        Dispatch answered = new Dispatch();
        SpringCalls.startMvc(answered);
        SpringCalls.mvc(answered);
        Dispatch redispatched = new Dispatch();
        SpringCalls.startMvc(redispatched);
        SpringCalls.mvc(redispatched);
        SpringCalls.startMvc(redispatched);
        SuiteMark.afterTest = SpringCalls::flush;
        mark.end = SuiteMark.now();
        mark.write();
        SpringCalls.flush();

        // A thread of the first test gets its answer while the next test runs.
        SuiteMark next = new SuiteMark();
        next.test = "Api#next";
        SpringCalls.mvc(redispatched);
        next.end = SuiteMark.now();
        next.write();
    }
}
""")
    subprocess.run(
        ["javac", "-d", tmp_path, SUPPORT / "SuiteMark.java", SUPPORT / "SpringCalls.java", harness], check=True
    )
    marks = tmp_path / "marks.jsonl"
    subprocess.run(
        ["java", "-cp", tmp_path, "lesstests.Dispatch"],
        env={**os.environ, "LESSTESTS_MARKS": str(marks)},
        check=True,
    )
    rows = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    for row in (rows[0], rows[2]):
        assert set(row) == {"ns", "error", "method", "target", "request_body"}
        assert (row["method"], row["target"], row["request_body"]) == ("POST", "/pets", "AQI=")
    join = SuiteJoin.read(marks)
    calls = join.run_folder(tmp_path).calls
    assert [(call.test, call.target) for call in calls] == [("Api#test", "/pets")] * 3
    assert [call.status for call in calls] == [None, 201, None]
    assert join.unanswered == 2
