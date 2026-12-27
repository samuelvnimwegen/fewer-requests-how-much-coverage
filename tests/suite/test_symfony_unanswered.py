import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite import php
from lesstests.suite.watch import SuiteJoin


@pytest.mark.skipif(shutil.which("php") is None, reason="needs the PHP CLI")
def test_symfony_records_only_unfinished_main_requests_as_unanswered(tmp_path: Path) -> None:
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/autoload.php").touch()
    helper = Path(php.__file__).parent / "plugin/lesstests.php"
    script = r"""
namespace PHPUnit\Runner;
interface BeforeTestHook {}
interface AfterTestHook {}
use LessTests\Recorder;
require $argv[1];

class Event {
    public $request;
    public $main;
    public function __construct($path, $main = true) {
        $this->request = new \ArrayObject();
        $this->path = $path;
        $this->main = $main;
    }
    public $path;
    public function isMainRequest() { return $this->main; }
    public function getRequest() { return $this; }
    public function getResponse() { return $this; }
    public function getRealMethod() { return 'POST'; }
    public function getRequestUri() { return $this->path; }
    public function getContent() { return 'sent'; }
    public function getStatusCode() { return 500; }
}

Recorder::begin();
$failed = new Event('/throws?count=1');
$answered = new Event('/handled');
$child = new Event('/internal', false);
Recorder::request($failed);
Recorder::request($child);
Recorder::request($answered);
Recorder::terminate($answered);
Recorder::terminate($child);
Recorder::end('Api::testFailure');
Recorder::begin();
Recorder::end('Api::testOther');
"""
    subprocess.run(
        ["php", "-r", script, str(helper)],
        cwd=tmp_path,
        env={**os.environ, "LESSTESTS_PHP_RUN": str(tmp_path)},
        check=True,
    )
    windows = (tmp_path / "windows.jsonl").read_text().splitlines()
    marks = tmp_path / "marks.jsonl"
    marks.write_text(
        "".join(
            json.dumps(dict(json.loads(line), test=str(i), outcome="passed")) + "\n" for i, line in enumerate(windows)
        )
    )
    rows = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    (missing,) = (row for row in rows if "error" in row)
    assert (missing["method"], missing["target"]) == ("POST", "/throws?count=1")
    assert base64.b64decode(missing["request_body"]) == b"sent"
    join = SuiteJoin.read(marks)
    calls = join.run_folder(tmp_path).calls
    assert [(call.target, call.status) for call in calls] == [("/handled", 500), ("/throws?count=1", None)]
    assert join.unanswered == 1
