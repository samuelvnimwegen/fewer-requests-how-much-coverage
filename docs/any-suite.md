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

## Recording several APIs in one run

Use one `--service NAME LISTEN UPSTREAM` per API instead of `--listen` and
`--upstream`. For example, with the login API on 7701 and the shop on 7702,
run this in one terminal.

```sh
lesstests watch --service login 7703 7701 --service shop 7704 7702 --out run
```

Use the variables your suite reads. In another terminal run the suite once,
serially. Stop `watch` with Ctrl-C after the tests finish, then join and reduce.

```sh
LOGIN_URL=http://127.0.0.1:7703 SHOP_URL=http://127.0.0.1:7704 \
    python -m pytest -p lesstests.suite.plugin --lesstests-marks run/marks.jsonl
# Stop watch before joining.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

Use unique names with ASCII letters, digits, underscores or dashes. A listen
port of `0` prints a free port. Each upstream can also be a host and port or
an HTTPS URL. One `--upstream-ca` applies to all HTTPS services.

The log and joined calls keep `service` separate from the original target.
Routes are learned per service. `GET login:/items`, `GET shop:/items` and the
ordinary path `GET /login:/items` are distinct. If a service gets no requests,
`watch` writes an empty service marker and both commands warn. Calls that
bypass a listener are invisible, even when other calls use it. Check the
counts against the servers. For `repair` use the real API addresses again.
The proxies are only needed while recording.

## Recording an HTTPS API

Point the tests at `http://127.0.0.1:7700`. Keep the listener on this machine.
Only the connection from the proxy to the API uses TLS.

```sh
lesstests watch --listen 7700 --upstream https://api.example.com/base --out run
```

A call to `/pets?limit=1` goes to `/base/pets?limit=1` on the API. The recording
keeps the path the test sent. Use a URL without credentials, query or fragment.
The proxy sets Host and uses the upstream DNS name for SNI. It checks the
certificate and hostname against the system trust roots. For a private CA, pass
`--upstream-ca test-ca.pem` to use that PEM trust bundle instead. The API must
accept HTTP/1.1. A failed TLS handshake gives a 502 and a recording error.

The proxy leaves redirects, cookies and bodies unchanged. Watch for warnings
on stderr. Following an absolute link to the real host skips the proxy, so
those requests are lost. A root relative link that already includes the base
can repeat it. Secure or Domain cookies may never return over local HTTP.
Check the client behaviour before trusting the pick.

The warnings look for absolute locations, links to the API host in common
headers and literal URLs in bodies, including escaped JSON slashes. The proxy
checks up to 8 MiB after gzip or deflate decompression. It cannot see traffic
sent directly to the API or find every encoded link.

Use your own test data on a shared remote API. Changes by others during a run
can change the answers and the tests that pass.

## Recording a pytest suite

Three steps make the layout from a real run. For IPv6 use brackets, for example `--listen [::1]:7700 --upstream [::1]:7701`. The proxy and the tests must run on one machine, since both write times of the same clock.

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

* The HTTP/1.1 proxy forwards response streams as they arrive. It keeps the body in memory until the answer ends. When a client leaves, the proxy waits up to about one second for the rest. After that or when you stop the proxy, it saves the bytes received so far. A stream ended this way uses the time the reply began so it can still belong to the test that read it. Chunk boundaries can change and chunk extensions are dropped. Response trailers reach the client but stay out of the recording.
* The proxy forwards request trailers named in the `Trailer` header. Undeclared trailers are dropped. It cannot switch protocols. A WebSocket upgrade request gets a 501 and an unexpected 101 from the service gives a 502. The error names the request.
* A request belongs to the test that was running when its answer came back. A test runs from before its first fixture to after its last cleanup.
* If the suite has its own environment without `lesstests`, use the second command printed by `watch`. It points `PYTHONPATH` at the installed plugin folder and loads `-p lesstests_marks`. The file needs only pytest and the standard library. The same command works with `PYTHONPATH=/path/to/lesstests/src/lesstests/suite/plugin` in a checkout.
* Both forms load the plugin explicitly, even with `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set.
* The tests must run one after another. With `pytest-xdist` two tests run at the same moment, and a time can not tell them apart.
* A test's outcome is the worst of its setup, call and teardown.
* For another runner, [send test ids to the local control port](control.md) or write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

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
