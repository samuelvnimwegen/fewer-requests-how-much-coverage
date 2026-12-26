# Suites of any framework

Start with the [quick start](quick-start.md) for a working example. This page explains the recording format and how to use your own suite. You need no API description or RESTCov.

## The layout

One JSON lines file. The first line is the head, and every other line is one request.

```json
{"tests": ["tests/test_pets.py::test_add", "tests/test_pets.py::test_get"], "outcomes": {"tests/test_pets.py::test_add": "passed", "tests/test_pets.py::test_get": "failed"}, "unowned": 2}
{"test": "tests/test_pets.py::test_add", "method": "POST", "target": "/pets?dryRun=true", "status": 201, "request_body": "eyJuYW1lIjogInJleCJ9", "answer_body": "eyJpZCI6IDF9"}
```

| Field | What it holds |
|---|---|
| `tests` | Every test of the run, in run order, by the id the suite's own runner takes |
| `outcomes` | `passed`, `failed` or `skipped` per test |
| `unowned` | How many requests were answered while no test was running. They are counted and not kept. |
| `test` | The test that was running when the request was answered |
| `target` | The path and query as sent |
| `request_body`, `answer_body` | The raw bodies in base64. A gzip body may stay compressed. |

* Headers are omitted. URLs and bodies can still hold secrets, such as a password sent to a login. Keep recordings private.
* Setup and cleanup count for the test they ran under. The setup of a fixture shared by a module counts for the first test that asked for it, and its cleanup for the last test of that module.
* Any runner can write this file. It needs the requests with their arrival times, which a proxy in front of the API gives for any language, and the start and end time of every test.

## Recording a pytest suite

Three steps make the layout from a real run. The proxy and the tests must run on one machine, since both write times of the same clock.

```bash
# 1. A proxy on the port the tests call. It forwards to the API and writes runs/meili/exchanges.jsonl.
lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out runs/meili

# 2. The whole suite, once, with the marks plugin. `watch` prints this line with the right paths.
python -m pytest -p lesstests.suite.plugin --lesstests-marks runs/meili/marks.jsonl

# 3. Stop the proxy with Ctrl-C, then give every request its test.
lesstests join --run runs/meili
```

| File in the run folder | Written by | What it holds |
|---|---|---|
| `exchanges.jsonl` | `watch` | One line per request with its answer and the time the answer came back. No headers. A request the API never answered has a line with its error, and `join` counts those. |
| `marks.jsonl` | the plugin | One line per test with its id, its start and end time and its outcome |
| `suite.jsonl` | `join` | The layout above |

* A request belongs to the test that was running when its answer came back. A test runs from before its first fixture to after its last cleanup.
* If the suite has its own environment without `lesstests`, use the second command printed by `watch`. It points `PYTHONPATH` at the installed plugin folder and loads `-p lesstests_marks`. The file needs only pytest and the standard library. The same command works with `PYTHONPATH=/path/to/lesstests/src/lesstests/suite/plugin` in a checkout.
* Both forms load the plugin explicitly, even with `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set.
* The tests must run one after another. With `pytest-xdist` two tests run at the same moment, and a time can not tell them apart.
* A test's outcome is the worst of its setup, call and teardown.
* For another runner, write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

## The items

Every item starts with the name of its family.

| Family | One item means |
|---|---|
| `operation` | A test called one operation, like `GET /pets/{id}` |
| `status` | An operation answered with one status code |
| `parameter` | An operation got one query parameter name |
| `answer` | An answer of an operation held one JSON field. Array positions count as the same path. |
| `commands`, `modes`, `fields`, `readbacks` | The four traffic families of `select --traffic`, read the same way |

The first four stand in for what RESTCov reads from an API description.

### Operations without a description

An operation is the method plus a route shape learned from the whole recording. A path segment becomes a variable when one of these holds:

1. It is a whole number, a uuid or a mixed token of ten or more characters.
2. Its text was sent or answered as a string value of three or more characters somewhere in the recording. A value that sits under three or more different parents stays a word of the API, like `search`.
3. It shares an inner child with a sibling, like `/collections/a/points/scroll` and `/collections/b/points/scroll`. The shared child must be a word. An id under both, as in `/pets/1/tags` and `/owners/2/pets`, does not count.

The rule works from the root down, so a variable found at one depth shapes the parents below it. It can both merge two operations and split one. It is a guess from traffic, so read the operations it names before trusting a pick on a new suite.

## reduce

```bash
lesstests reduce --recording runs/meili/suite.jsonl --out runs/meili/reduced --budgets cover 50 25
```

| Option | What it does |
|---|---|
| `--recording` | A suite recording in the layout above |
| `--out` | The folder for the pick lists |
| `--report` | Explain the picks and the limits of each percentage budget |
| `--keep` | File of test ids to include in every pick, one per line |
| `--budgets` | `cover` (the default) for the smallest suite that keeps every item, or percentages of the pool to keep |

* The pool holds the tests that passed in the recording and own at least one request. A failed or skipped test is never picked, and neither is a test that sent nothing.
* `cover` keeps every item a test of the pool reaches with the fewest tests, then the fewest requests. A percentage keeps that share of the pool with the most items, then the fewest requests. Both use the selectors of `select`.
* The request count of a pick is an estimate. The setup requests of a shared fixture count for the first test that used it and its cleanup requests for the last, so a pick that drops those tests and keeps another user of the fixture sends a few more.
* A pick is made from the recording alone. Nothing here runs the smaller suite, so a kept test can still need a dropped one.

| File in `--out` | What it holds |
|---|---|
| `cover.txt`, `50.txt`, ... | One list per budget, with one test id per line in run order |
| `order.txt` | Every recorded test in run order, which `repair` takes as `--order` |
| `reduction.json` | The size of the suite and the pool, the items per family, and per budget the tests, requests and items it keeps |

When reusing an output folder, `reduce` removes obsolete pick lists named in the previous
`reduction.json` and replaces the previous reduction report. Use a separate folder to keep both runs.

### Keep specific tests

Put exact ids from `order.txt` in a separate file such as `must.txt`. For
example, you may always want a test that caught a billing bug. Use one id per
line. Blank lines are ignored and duplicates count once.

```bash
lesstests reduce --recording run/suite.jsonl --keep must.txt --out pick --budgets cover 50 --report
```

The cover uses the fewest additional tests needed for the items the listed
tests leave open. A percentage counts the listed tests inside its budget and
fills the remaining places for the most coverage. Both break ties by the
fewest requests. Picks stay in run order.

An empty list, an unknown id or a budget smaller than the list stops the
command before it replaces any pick. An unknown id can be a typo or a renamed
test. Failed and skipped tests lack a passing run to rely on. Tests without
requests have no recorded REST items. The command identifies each of these
entries so you can correct the list or record again.

For each budget, `only_keep` in `reduction.json` counts listed tests absent
from the pick the tool would make without the list. A different tie can
produce another pick. This comparison takes an extra selection per budget.
The minimum loss and tests needed for full coverage in the report include
the required tests.

## Reading the report

```bash
lesstests reduce --recording run/suite.jsonl --out comparison --budgets cover 50 25 --report
```

Open `comparison/report.html` offline or read `comparison/report.md`. Both
explain the original pick, before any repair. Each row for a dropped test
names the first kept test with the same operation and status, or says that
the pair was lost. Two tests can get the same answer and check different things.
Keeping every item cannot guarantee that you will catch the same bugs.

The report lists failed tests, skipped tests and tests without requests
separately. Only passing tests with requests count towards the budget.
If just one of these tests reaches an item, the report names that test.

For each percentage, compare **Minimum loss** with **Actual loss**.
For example, if those numbers are 1 and 2 for operation and status pairs,
any pick that small loses at least one pair. This pick lost two. A different
pick can save a pair but may lose other items. Each row considers one kind
of item on its own. The report lists every item the pick lost.

These extra calculations can take time on large suites. They need no new test
run. `limits.json` holds the same counts per percentage and the missing items.
It holds an empty object when only the cover is requested.
Keep the reports private. They can include test ids, routes, field names and
command or mode values.
