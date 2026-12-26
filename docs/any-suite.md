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

A shared lookup path alone does not turn a collection into a variable if the recording
shows a POST that returned 201 at that collection and a direct child with a number,
UUID or mixed token. For example, `/books/slug/abc` and `/authors/slug/xyz` can stay
separate when both collections show creation and item calls. A name seen as a value
can still group. This rule can split a real variable if a tenant name itself has both
kinds of calls. It only protects the collection word, so creating issues under
`/projects/a/issues` and `/projects/b/issues` still allows the project names to group.

Version markers such as `v1`, `v2.0` and `v3beta1` and the word just before them stay fixed. This keeps `/users/v1` and `/books/v1` separate. It can split a route if the word before the version is a tenant name.

The tool splits the path before decoding each segment. It keeps empty segments, including a final slash, so `/files/a%2Fb`, `/files/a/b` and `/files/a/b/` stay distinct.

The rule works from the root down, so a variable found at one depth shapes the parents below it. It can both merge two operations and split one. It is a guess from traffic, so read the operations it names before trusting a pick on a new suite.

### Operations from a description

```bash
lesstests reduce --recording run/suite.jsonl --openapi openapi.json --out pick
```

Give `--openapi` a local OpenAPI 3 or Swagger 2 file in JSON or YAML. The tool uses
the paths and methods in the file. It does not check parameter types or follow
links to other path definitions. The other items still come from the recording.

* A fixed path like `/pets/findByStatus` wins over `/pets/{id}`. Among templates,
  more fixed text wins, then fewer variables. Each variable needs at least one
  character. A segment can hold several, as in `/files/{name}.{ext}`.
  An encoded slash stays in its segment and a final slash counts.
* The server path or Swagger `basePath` must match too. Server variables use their
  defaults. Use `--base-path /api/v2` to replace the prefix, or `--base-path /` to
  clear it. For example, use the latter if a proxy removed the prefix.
* The tool keeps the guess for a missing method, a path it cannot match or a tie
  between paths. The printed report and the `routes` entry in `reduction.json`
  give counts and call numbers for both sources. Call 1 is the first request
  after the head, including calls of tests outside the pool.
* For absolute URLs the tool checks the server host and keeps different origins
  separate. With several origins and no host in the file, it guesses the routes
  of absolute URLs. A path without a host forms its own group. The report warns
  when a match has no host to check. This includes recordings from `watch`.
  Record services separately if they share paths and the recording omits hosts.

## gaps

```bash
lesstests gaps --recording run/suite.jsonl --openapi api.yaml
```

Check what the whole suite missed before choosing a smaller suite. The table
counts documented items once per operation. The command creates a private
`run/gaps.json` beside the recording. Use `--out another.json` to choose a new
file. It refuses to overwrite a file. Keep the report private because it names
operations and query parameters from the description.

Add `--show` to print up to 40 items no test reached, with operations first,
then missing statuses and query names per operation. Leave it off in public logs.

| Item | Counting rule |
|---|---|
| Operation | Include deprecated operations. Use the same routes and `--base-path` as `reduce`. Several servers for one method and path count once. A call matching two distinct operations at the same URL is unmatched. |
| Status | Count each response choice once. An exact code wins, then its range such as `4XX`, then `default`. A 404 that matches an exact code leaves the other two untouched. |
| Query | Include optional and required names on paths and operations, including local parameter references. Names are case sensitive. Empty values count and repeats count once. |
| Test result | A passing test wins. `only_nonpassing` lists items reached only by failed or skipped tests and names their outcomes. `never` lists items no test reached. Calls outside tests are ignored. |
| Other calls | `unmatched` lists calls without a clear documented route, including method, host and prefix mismatches. `undocumented_status` lists calls to matched operations without a matching response choice. |

Both call lists give the outcome, status and call number starting at 1 after the
recording head. Look up the path there. The report omits recorded URLs, bodies
and test ids. Inline path references and external parameter references first.
A gap shows missing traffic. It says nothing about what the tests assert.

## reduce

```bash
lesstests reduce --recording runs/meili/suite.jsonl --out runs/meili/reduced --budgets cover 50 25
```

| Option | What it does |
|---|---|
| `--recording` | A suite recording in the layout above |
| `--out` | The folder for the pick lists |
| `--openapi` | Optional OpenAPI 3 or Swagger 2 file |
| `--base-path` | Replace the server path from `--openapi` |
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
