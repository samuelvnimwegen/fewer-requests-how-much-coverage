# Commands

## Try the example

[examples/test_counter.py](../examples/test_counter.py) has four tests and starts its own small API.

```bash
git clone https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage
cd fewer-requests-how-much-coverage
python -m venv .venv && . .venv/bin/activate && pip install . pytest
export COUNTER_PORT=18799
lesstests auto --upstream 127.0.0.1:18799 --out /tmp/run -- python -m pytest -q examples/test_counter.py
```

The pick keeps two of the four tests. One of them reads a counter that an earlier test raised, so it fails alone and `repair` adds that earlier test back.

## The steps

| Command | What it does | Writes |
|---|---|---|
| `record` | Runs the suite through the proxy | `recording.jsonl` |
| `reduce` | Picks the smaller suite | `kept.txt`, `reduction.json` |
| `repair` | Runs the pick alone and adds back what it needs | `repaired.txt` |
| `auto` | Does these three in one go | all of these |
| `faults` | Plants wrong answers and counts how many the pick catches | `faults.json` |
| `bench` | Times the full suite and the pick in turns | |
| `compare` | Shows which tests differ between two recordings | |
| `coverage` | Counts what the suite covers of an OpenAPI file | |

`lesstests COMMAND --help` lists every option. The ones that matter most:

* `--upstream` is the address of the API and `--port` fixes the port of the proxy, for a suite with a URL that can't change. Start the API on another port then.
* `{proxy}` in the test command becomes the URL of the proxy, for a suite with its own setting: `-- env API_URL={proxy} npm test`.
* `--reset` is a shell command that puts the API back in its start state. It has to wait until the API answers again. `--reset-when` runs it before `every-test`, only `after-writes`, or `once`. The default is `every-test`. Use `once` when tests build on each other.
* `--openapi` gives `reduce` the exact routes. Without it the tool learns from the traffic which parts of a path are ids.
* `--share 0.5` keeps half of the tests and as many items as fit in there.
* `--keep names.txt` holds tests that always stay.
* `--paper-items` makes `reduce` count the eight coverage criteria of the thesis instead of the traffic.

## How a pick is made

Every passed test gets a set of items. An item is one fact that its traffic shows, such as a status on a route, a parameter or a field in an answer. An exact solver then finds the fewest tests that together show every item, and among those the ones with the fewest requests. `reduction.json` says for each kept test which items no other kept test has.

Tests that failed stay out of the pick, since a red test proves nothing. `reduction.json` names them.

Run `repair` from the folder where you recorded. It needs about 13 runs for one missing test in a suite of a thousand, because it halves the list of earlier tests each time.

## How the thesis compares suites

`lesstests coverage --recording run --openapi api.json --compare random greedy fast++` prints the eight criteria for the full suite, and what `reduce` and each baseline keep at 75, 50 and 25 percent of the tests.
