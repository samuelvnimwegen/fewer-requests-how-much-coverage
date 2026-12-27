import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from java_harness import JavaHarness

from lesstests.suite.jvm import SUPPORT
from lesstests.suite.watch import SuiteJoin


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_mockmvc_dispatch_without_a_result_counts_once(tmp_path: Path, java_harness: JavaHarness) -> None:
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
    java_harness.compile(harness, tmp_path)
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


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_clients_keep_failed_calls_and_ignore_answers_after_the_test(tmp_path: Path) -> None:
    (tmp_path / "io/restassured").mkdir(parents=True)
    (tmp_path / "io/restassured/Client.java").write_text("""
package io.restassured;

public class Client {
    public static void call(Runnable call) { call.run(); }
}
""")
    harness = tmp_path / "Clients.java"
    harness.write_text("""
package lesstests;

import io.restassured.Client;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.net.URI;

public class Clients {
    public static class Apache {
        final String uri;
        Apache(String uri) { this.uri = uri; }
        public Object getRequestLine() { return this; }
        public String getMethod() { return "POST"; }
        public String getUri() { return uri; }
        public Object getEntity() { return this; }
        public boolean isRepeatable() { return !uri.endsWith("/once"); }
        public InputStream getContent() { return new ByteArrayInputStream(new byte[]{1, 2}); }
    }

    public static class Answer {
        public Object getStatusLine() { return this; }
        public int getStatusCode() { return 201; }
        public Object getEntity() { return null; }
    }

    public static class Connector {
        final Object delegate;
        Connector(Object delegate) { this.delegate = delegate; }
    }

    static class MockMvcHttpConnector {}

    public static class Web {
        final Object request = null;
        final Object response = null;
        public Object getMockServerResult() { return null; }
        public String getMethod() { return "GET"; }
        public URI getUrl() { return URI.create("http://localhost/web/late"); }
        public Web getStatus() { return this; }
        public int value() { return 200; }
    }

    static void web(String method, String path, Object delegate) {
        SpringCalls.startExchange();
        SpringCalls.startWeb(new Connector(delegate), method, URI.create("http://localhost" + path));
    }

    public static void main(String[] args) throws Exception {
        SuiteMark mark = new SuiteMark();
        mark.test = "Api#test";
        SpringCalls.startApache(new Apache("/app"));
        Client.call(() -> SpringCalls.startApache(new Apache("/rest/failed")));
        Client.call(() -> SpringCalls.startApache(new Apache("/rest/once")));
        Apache answered = new Apache("/rest/answered");
        Client.call(() -> SpringCalls.startApache(answered));
        Client.call(() -> SpringCalls.apache(new Answer(), answered));
        Apache late = new Apache("/rest/late");
        Client.call(() -> SpringCalls.startApache(late));
        web("GET", "/mvc", new MockMvcHttpConnector());
        web("GET", "/web/failed", "");
        web("POST", "/web/upload", "");

        // A filter can send one exchange twice.
        web("GET", "/web/late", "");
        Runnable again = () ->
                SpringCalls.startWeb(new Connector(""), "GET", URI.create("http://localhost/web/late"));
        again.run();
        Thread other = new Thread(again);
        other.start();
        other.join();
        SuiteMark.afterTest = SpringCalls::flush;
        mark.end = SuiteMark.now();
        mark.write();

        SuiteMark next = new SuiteMark();
        next.test = "Api#next";
        Client.call(() -> SpringCalls.apache(new Answer(), late));
        SpringCalls.web(new Web());
        next.end = SuiteMark.now();
        next.write();
    }
}
""")
    sources = [SUPPORT / "SuiteMark.java", SUPPORT / "SpringCalls.java", tmp_path / "io/restassured/Client.java"]
    subprocess.run(["javac", "-d", tmp_path, *sources, harness], check=True)
    marks = tmp_path / "marks.jsonl"
    env = {**os.environ, "LESSTESTS_MARKS": str(marks)}
    result = subprocess.run(["java", "-cp", tmp_path, "lesstests.Clients"], env=env, capture_output=True, check=True)
    assert result.stderr == b""
    calls = SuiteJoin.read(marks).run_folder(tmp_path).calls
    assert {call.test for call in calls} == {"Api#test"}
    assert sorted((call.target, call.status, call.request_body, call.incomplete_upload) for call in calls) == [
        ("/rest/answered", 201, b"\x01\x02", False),
        ("/rest/failed", None, b"\x01\x02", False),
        ("/rest/late", None, b"\x01\x02", False),
        ("/rest/once", None, b"", True),
        ("/web/failed", None, b"", False),
        ("/web/late", None, b"", False),
        ("/web/upload", None, b"", True),
    ]
