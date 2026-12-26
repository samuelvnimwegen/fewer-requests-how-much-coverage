# Try lesstests with pytest

`lesstests` picks a smaller set of tests from the HTTP traffic of a REST API suite.
It looks at things like routes, status codes and JSON fields. **A smaller suite can
miss bugs the full suite finds**, even if it covers every item in the recording.

## Install

Use Python 3.12 or newer on Linux or macOS. Save the [release wheel](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/releases/download/lesstests-v1.0.0/lesstests-1.0.0-py3-none-any.whl)
and [test_counter.py](https://raw.githubusercontent.com/samuelvnimwegen/fewer-requests-how-much-coverage/lesstests-v1.0.0/examples/test_counter.py)
in an empty folder. The example starts its own API on port 8765. Open two terminals in that folder.

In the first terminal, install the wheel and start the proxy on port 8766.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install ./lesstests-1.0.0-py3-none-any.whl pytest
lesstests --version
lesstests watch --listen 8766 --upstream 8765 --out run
```

## Run the suite

Wait for the proxy to print its pytest command. In the second terminal, send the tests
through the proxy and record their times. Run tests one after another on the same
machine as the proxy. Overlapping tests make it impossible to tell which sent a request.

```bash
. .venv/bin/activate
API_PORT=8766 python -m pytest -q -p lesstests.suite.plugin --lesstests-marks run/marks.jsonl test_counter.py
```

When all four tests pass, press Ctrl+C in the first terminal. Continue in the second.

## Pick and check the tests

```bash
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
cat pick/cover.txt
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked \
    --run 'python -m pytest {tests} --junitxml={report}' &&
    cat checked/repaired.txt
```

`join` matches five requests to four tests. `reduce` picks the fewest passing tests
that cover all the items seen in passing tests with requests. Here it keeps
`test_second_increment` and `test_reset`. It never edits your tests.

A kept test can need a dropped one. Without `test_increment`, the second increment
gets 1 instead of 2. `repair` runs the pick twice, tries earlier tests and checks
the result twice. Here it restores `test_increment` and all three tests pass.
Read `checked/repair.json` for the outcome of each check. With the original 1.0.0 wheel,
check that `green` is true yourself. That release can exit successfully even for a red list.

## Use your own API

Point your suite at the proxy and set `--upstream` to the real HTTP server.
Use a fresh run folder and keep it private. URLs and bodies can contain secrets.
During repair, point tests directly at the API and reset its state before each run.
The example starts fresh with each pytest process. For a persistent server, use
[`--before`](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/lesstests-v1.0.0/docs/commands.md#repair).
See [recording other suites](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/lesstests-v1.0.0/docs/any-suite.md)
for separate environments, other runners and percentage budgets.
