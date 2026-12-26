# Try lesstests with pytest

Run four tests through a proxy, pick two, then check why you need a third.
One command does this in one terminal. It never edits your tests.
**A smaller suite can miss bugs** even when it keeps every recorded item.

## Install

Use [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer on Linux or macOS.
From a checkout with the `auto` command, run `uv build --wheel`. Copy the
wheel from `dist/` and [test_counter.py](../examples/test_counter.py) into an
empty folder. Open a terminal there. The original 1.0.0 release lacks `auto`.

```bash
uv venv
. .venv/bin/activate
uv pip install ./lesstests-*.whl pytest
lesstests --version
```

## Run the suite and check the pick

The example starts a fresh counter API for each pytest run. Choose a free port
for it. The proxy picks its own port and gives it to the tests in `API_PORT`.

```bash
export COUNTER_PORT=$(python -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
lesstests auto --upstream "$COUNTER_PORT" --out run --repair --report -- python -m pytest -q test_counter.py
cat run/pick/cover.txt
cat run/checked/repaired.txt
```

Five requests belong to four passing tests. The smallest pick that keeps every
recorded item has two tests, `test_second_increment` and `test_reset`.
Open `run/pick/report.html` or read `run/pick/report.md` to see which kept
test still covers each operation and status code of the two dropped tests.

Without `test_increment`, the second increment gets 1 instead of 2. Repair
runs the pick twice, tries earlier tests and checks the result twice. Here it
restores `test_increment` and all three pass. Read `run/checked/repair.json`
for the outcome of each check. Omit `--repair` to run only the original suite.

## Use your own API

Set `--upstream` to the real HTTP server. If your tests read a base URL,
give its variable name with `--url-env BASE_URL`. Run tests one at a time.
Choose a new folder for each run and keep it private. URLs and bodies can
contain secrets. Repair talks directly to the API. For a persistent server,
use [`--before`](commands.md#auto) to reset it before each run.

See [recording other suites](any-suite.md) for other runners and percentage budgets.
