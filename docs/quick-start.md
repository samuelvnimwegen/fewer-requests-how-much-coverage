# Try lesstests with pytest

Run four tests through a proxy, pick two, then check why you need a third.
One command does this in one terminal. It never edits your tests.
**A smaller suite can miss bugs** even when it keeps every recorded item.

## Install

Use [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer on Linux or macOS.
In the root of this checkout, run `uv build --wheel`. Copy the
wheel from `dist/` and [test_counter.py](../examples/test_counter.py) into an
empty folder. Open a terminal there. The original 1.0.0 release lacks `auto`.

```bash
uv venv
. .venv/bin/activate
uv pip install ./lesstests-*.whl pytest
lesstests --help
```

Look for `auto` and `daily` in the help. If they are missing, you have the old release. Both can print version 1.0.0.

## Run the suite and check the pick

The block below makes one list. To make a plan for **every push**, put `LESSTESTS_SOURCES=1` before `lesstests auto`
and follow [the daily steps](daily.md) after repair.

The example starts a fresh counter API for each pytest run, so you start no server.
The first line finds a free port for it. The proxy picks its own port and gives it to the tests in `API_PORT`.
For [parallel recording](any-suite.md#parallel-recording), use a separate proxy port for each worker.

```bash
export COUNTER_PORT=$(python -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
lesstests auto --upstream "$COUNTER_PORT" --out run --repair --report -- python -m pytest -q test_counter.py &&
    cat run/pick/cover.txt &&
    cat run/checked/repaired.txt
```

Five requests belong to four passing tests. The smallest pick that keeps every
recorded traffic item has two tests, `test_second_increment` and `test_reset`.
Open `run/pick/report.html` or read `run/pick/report.md` to see which kept
test still covers each operation and status code of the two dropped tests.

Without `test_increment`, the second increment gets 1 instead of 2. Repair
runs the pick twice, tries earlier tests and checks the result twice. Here it
restores `test_increment` and all three pass.

`run/checked/repaired.txt` is the list to use. With pytest 8.2 or newer you run it with
`python -m pytest @run/checked/repaired.txt`. [Other runners](commands.md#run-the-finished-list) have their own command,
and that part also says how a CI job uses the list. Your test files stay as they are. Read `run/checked/repair.json`
for the outcome of each check. Omit `--repair` to run only the original suite.
A red or unverified list stops the command with exit code 1. In the original
1.0.0 wheel, check that `green` is true in `repair.json` yourself. That version
can return success for a red list.

## Install in your project

Run `uv build --wheel` in this checkout and copy the new wheel from `dist/` to
your project root. Open a terminal there. Activate your Python test environment.
The wheel needs Python 3.12 or newer.
For Node, create one with `uv venv` and activate it with `. .venv/bin/activate`.
Run `uv pip install ./lesstests-*.whl` and check for `auto` and `daily` in
`lesstests --help`. Continue with [your runner](../README.md#what-do-you-use).

## Use your own API

Do your tests call the app object directly, such as `TestClient(app)`? Then
[record them without a proxy](pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server).
If your API runs on port 8000 and your tests read its address from `BASE_URL`, run this.

```bash
lesstests auto --upstream 8000 --url-env BASE_URL --out run --repair -- python -m pytest tests
```

If you have an OpenAPI file, add `--openapi openapi.json` to this command. FastAPI normally serves it at `/openapi.json`. For an existing recording,
run `lesstests reduce --openapi openapi.json --recording run/suite.jsonl --out pick`.

Set `--upstream` to the port of the real HTTP server. If your tests only read a port,
leave out `--url-env` and let them read `API_PORT`. Run tests one at a time.
Choose a new folder for each run and keep it private. URLs and bodies can
contain secrets. Repair talks directly to the API. For a persistent server,
use [`--before`](commands.md#auto) to reset it before each run.

See [recording other suites](any-suite.md) for other runners and percentage budgets.

## When tests pass but the proxy sees no requests

Check how the tests reach the API. FastAPI or Starlette `TestClient(app)`,
HTTPX with `ASGITransport(app=app)`, and the Flask and Django test clients
can call the app in process. Even a full URL can go straight to the app.
Setting `BASE_URL` alone cannot send these calls through the proxy.
[Record these clients in pytest](pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server)
to keep the fixtures and skip the proxy.

To use the proxy, start a test server with the same data and settings.
Give its port to `--upstream` and use `--url-env BASE_URL`. In a suite that
uses HTTPX, a fixture for this run can open a network client like this.

```python
import os

import httpx
import pytest


@pytest.fixture
def client():
    with httpx.Client(base_url=os.environ["BASE_URL"], follow_redirects=True) as client:
        yield client
```

Match your usual redirect setting. FastAPI TestClient follows redirects by default.
Keep the API path in your requests, for example `client.get("/api/users")`.
If a fixture starts the server, choose its port before running `auto` and
keep that port separate from the address the client reads. Check that the
same tests still pass and compare the server log with `suite.jsonl`.
A separate process may lose fixture overrides or access to in memory data.
