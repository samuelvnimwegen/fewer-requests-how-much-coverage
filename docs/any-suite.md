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

### When the client calls the app directly

If the tests call a Python app without opening a socket, record them in the pytest process.
This works with Starlette and FastAPI `TestClient`, HTTPX `ASGITransport` and `WSGITransport`,
Flask and Werkzeug test clients, WebTest `TestApp` and django-webtest, Django `Client` and `AsyncClient`,
Django REST framework `APIClient` and Django Ninja `TestClient` and `TestAsyncClient`.
The same command works with Tornado's default client and a Tornado HTTP server started
in the test process. The server can choose a fresh local port for each test.

```bash
python -m pytest -p lesstests.suite.plugin --lesstests-in-process run/suite.jsonl
lesstests reduce --recording run/suite.jsonl --out pick
```

This writes the joined layout directly. You can also put the plugin folder on `PYTHONPATH` and
use `-p lesstests_marks` in the suite's environment. Keep the whole plugin folder together.
Use a fresh output file and keep it private. URLs and bodies can hold secrets.
If a test starts another pytest process, record that child suite separately with the plugin.

* The test running when the client sends the request owns it, including setup and cleanup.
  Concurrent requests started by one test all belong to it. Wait for background tasks and threads
  before the test ends. A thread that starts a request during the next test gives it to that next test.
  A followed redirect gives another request. Other network clients and websockets are outside this recording.
* Tornado's `AsyncHTTPTestCase.fetch`, `http_server_client` and `jp_fetch` use the default
  `SimpleAsyncHTTPClient`. The plugin checks the server port and records calls to `localhost`,
  `127.0.0.1` or `::1`. It copies upload and response chunks as they pass the client, including
  the body of each redirect before Tornado drops it. An HTTP error such as 404 has a row
  even when `fetch` raises. A connection that fails before the response finishes counts as
  unanswered. The curl client and servers in another process are outside this recording.
* Both recording modes only list tests that finished with a result. An interrupted attempt leaves
  its answered requests outside all tests. If the process exits abruptly, the direct file stays empty.
* With pytest-xdist, each worker records its own calls and sends them to the controller when it finishes.
  Leave out `--dist=each` because it runs each test on every worker under the same name.
  If a worker crashes before sending its recording, the controller names it and leaves the file empty.
  The test list follows the starts seen by the controller. Calls stay in order within a worker.
  A shared fixture can run once per worker. Rerunning the pick in one process can change its requests.
* The plugin keeps calls in memory until the session ends. It copies buffered bodies and observes
  streams as they are read. Unread streams can leave an empty or partial body. A custom upload stream
  that the client never buffers may also be missing. Django can lose the original path escaping.
* WebTest records each dispatch, including each redirect you follow. The answer is the body WebTest
  decoded. A WSGI adapter that passes the same request to Werkzeug or Django gets one row. A new
  request to a different path gets its own row. WebTest can lose the original path escaping.
* Django Ninja dispatches directly to the view. A path it cannot resolve never reaches a view
  and has no row. The plugin copies JSON and raw bodies and encodes form fields as a query string.
  Files supplied separately in `FILES` have no wire body to copy.
* If tests passed but no requests were recorded, check that the client is supported and the tests
  called the API. Use the proxy below for clients that connect to a network server.
* Check the pytest summary for unfinished response streams and requests without an answer.
  A client exception before a response is returned counts as unanswered and leaves no row.
  If several apps share a method and path, the layout cannot tell them apart.

#### Unread Flask responses

For `streams not read to the end`, try this in `conftest.py` only while recording small, finite Flask responses.

```python
from functools import partialmethod
from flask.testing import FlaskClient

FlaskClient.open = partialmethod(FlaskClient.open, buffered=True)
```

This reads responses into memory and can change when a stream closes. Remove it before checking the pick.
Django clients already expose ordinary bodies. For streaming responses the plugin only sees what the test reads.

### When the client uses a network port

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
