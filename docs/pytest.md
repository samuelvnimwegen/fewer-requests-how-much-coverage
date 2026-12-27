# Recording a pytest suite

[Install the wheel](quick-start.md#install-in-your-project) in your test environment. Follow
[these privacy rules](any-suite.md#keep-the-run-private) for all recordings.

## Local HTTP server

Start the API on a free port, here 8000. Make sure the tests read `API_PORT`.
For a URL such as `http://127.0.0.1:8000`, add `--url-env BASE_URL` using the name
your client reads. For a stateful API, add [a reset command](commands.md#auto).

**Once**. Run the full suite, pick tests and check the pick.

```bash
lesstests auto --upstream 8000 --out run --repair -- python -m pytest tests
```

Then [run the finished list](commands.md#run-the-finished-list) with pytest 8.2 or newer, also in a CI job.

```bash
python -m pytest @run/checked/repaired.txt
```

**Every push**. Instead start with [the daily recipe](daily.md#make-the-plan-locally).
It sets `LESSTESTS_SOURCES=1` before recording. For a manual proxy, set that variable
on pytest and pass the folder from `reduce` to `daily --pick`.

## When the client calls the app directly or uses an aiohttp test server

For **every push**, start with [the direct daily recipe](daily.md#direct-pytest-clients).
For **one run**, check the pick from your project root with a fresh app each time.
Use `lesstests auto --in-process --out run --repair -- python -m pytest tests`.

Ask the recorder to save the routes of the apps that handled requests during tests.

```bash
lesstests auto --in-process --openapi app --out run -- python -m pytest tests
lesstests gaps --recording run/suite.jsonl --openapi run/openapi.json
```

This needs serial pytest. The recorder calls FastAPI `openapi()`, reads APIFlask
`spec`, uses Django Ninja `get_openapi_schema(path_prefix="")` with its own
test client and a NinjaAPI instance, or converts Litestar `openapi_schema` with `to_schema()`.
The recorder keeps up to 1,000 app instances until the last test has finished.
Only then does it read each description. If all paths and HTTP methods agree,
it saves the first description, even if other details differ. Otherwise it
names a differing operation and stops before picking. Too many instances,
no supported app or an unusable description also stop the pick. Keeping each
instance alive can cost memory. For a large app factory, pass a file instead.
For an app behind a wrapper, a Django Ninja router alone or a Connexion app,
pass the description file instead. Write `--openapi ./app` for a file named
`app`. The description can contain private examples. Keep it with the recording.

If the tests call a Python app without opening a socket, record them in the pytest process.
This works with Starlette and FastAPI `TestClient`, Litestar `TestClient` and `AsyncTestClient`,
HTTPX `ASGITransport` and `WSGITransport`,
Flask and Werkzeug test clients, WebTest `TestApp` and django-webtest, Django `Client` and `AsyncClient`,
Django REST framework `APIClient` and Django Ninja `TestClient` and `TestAsyncClient`.
The same command works with Tornado's default client and a Tornado HTTP server started
in the test process. The server can choose a fresh local port for each test.

The same option records HTTP calls to aiohttp `TestServer` and `RawTestServer`, including
`aiohttp_client` and `aiohttp_server` fixtures. They open real sockets on ports chosen at run time.
The plugin observes the server, so the client can also be a regular HTTP client.

If you only want to record and reduce, use these commands instead.

```bash
python -m pytest -p lesstests.suite.plugin --lesstests-in-process run/suite.jsonl
lesstests reduce --recording run/suite.jsonl --out pick
```

This writes the joined layout directly. You can also put the plugin folder on `PYTHONPATH` and
use `-p lesstests_marks` in the suite's environment. Keep the whole plugin folder together.
The suite's environment needs Python 3.10 or newer. I checked it with Python 3.10 to 3.14, pytest 7.0 to 9.2,
pytest-xdist 2.5 to 3.9 and pytest-asyncio 0.18 to 1.5.
Use a fresh output file and keep it private. URLs and bodies can hold secrets.
If a test starts another pytest process, record that child suite separately with the plugin.

* With `-p`, requests sent while importing `conftest.py` count outside all tests. They add no items
  to any test. With pytest-xdist, the controller and each worker can import the file.
  The plugin waits for your suite to import each client. If `conftest.py` inserts a client
  directly into `sys.modules`, calls before pytest finishes loading that file can be missed.
* The test running when the client sends the request owns it, including setup and cleanup.
  Concurrent requests started by one test all belong to it. Wait for background tasks and threads
  before the test ends. A thread that starts a request during the next test gives it to that next test.
  A followed redirect gives another request. A WebSocket gives one row with status 101 and its messages are not recorded. For Django Channels this needs `connect()` of a `WebsocketCommunicator`. Its other communicators and calls to other network servers are outside this recording.
* On an aiohttp test server the owner is the test running when the server starts handling the request.
  The plugin observes uploads through the end of the handler and response chunks before transport compression.
  A file sent directly by the operating system can bypass the writer. Its status is recorded but its
  body can be missing. A missing body of known positive length counts as an unfinished stream.
* Tornado's `AsyncHTTPTestCase.fetch`, `http_server_client` and `jp_fetch` use the default
  `SimpleAsyncHTTPClient`. The plugin checks the server port and records calls to `localhost`,
  `127.0.0.1` or `::1`. It copies upload and response chunks as they pass the client, including
  the body of each redirect before Tornado drops it. An HTTP error such as 404 has a row
  even when `fetch` raises. A connection that fails before the response finishes counts as
  unanswered. The curl client and servers in another process are outside this recording.
* The direct recording only lists tests that finished with a result. An interrupted attempt leaves
  its answered requests outside all tests. If the process exits abruptly, the direct file stays empty.
  If the run stops early, for example with `-x` or `--maxfail`, the head says `"complete": false`.
  These rows are for diagnosis only. Record the full suite again. A finished suite can have failing tests.
  With a proxy, an interrupted pytest run leaves an incomplete marks log that blocks the join.
* With pytest-xdist, each worker records its own calls and sends them to the controller when it finishes.
  With `LESSTESTS_SOURCES=1`, workers also send test file hashes for a [daily plan](daily.md).
  A retry or a disagreement between workers leaves that test without a hash.
  Add `-n 0` to the pytest command that uses `--lesstests-daily` to run the plan in one process.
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
  A client exception before a response is returned counts as unanswered and keeps the request with a null status.
  So does an error of the app while a Starlette, FastAPI, Litestar or `WSGITransport` client reads the answer.
  If several apps share a method and path, the layout cannot tell them apart.

### Unread Flask responses

For `streams not read to the end`, try this in `conftest.py` only while recording small, finite Flask responses.

```python
from functools import partialmethod
from flask.testing import FlaskClient

FlaskClient.open = partialmethod(FlaskClient.open, buffered=True)
```

This reads responses into memory and can change when a stream closes. Remove it before checking the pick.
Django clients already expose ordinary bodies. For streaming responses the plugin only sees what the test reads.

### Django projects that use manage.py test

Install pytest and pytest-django in the project's test environment. Find the settings
module in `manage.py` or the project's test command. From the directory with `manage.py`,
compare the test names and results before picking. Here is an example from Healthchecks.

```bash
python manage.py test hc.api.tests.test_get_check -v 2
python -m pytest --ds=hc.settings -v hc/api/tests/test_get_check.py
PYTEST_ADDOPTS="--ds=hc.settings" lesstests auto --in-process --out run --repair -- \
    python -m pytest hc/api/tests/test_get_check.py
```

Use your own settings and test path. Put `--ds` in `PYTEST_ADDOPTS` for `auto` so repair
gets the same settings. For a single class, use `path/to/test_views.py::MyTestCase`.
If the results differ, check what the project's own runner sets up before using the pick.

Both runners passed the same 10 tests in this Healthchecks module, 4 in the Knox
login class and 14 in the Django notifications pages class. The Healthchecks pick
kept 8 tests, covered all 130 items and passed twice.

## When the client uses a network port

Three steps make the layout from a real run. For IPv6 use brackets, for example `--listen [::1]:7700 --upstream [::1]:7701`. The proxy and the tests must run on one machine, since both write times of the same clock.
If the API or tests run in a container, see [Docker Compose on Linux](containers.md).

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
| `exchanges.jsonl` | `watch` | The request time `sent_ns` and the answer or error time `ns`, in nanoseconds. No headers. |
| `marks.jsonl` | the plugin | One line per test with its id, its start and end time and its outcome. `websockets` holds a hash of the path and query of each WebSocket the test opened with Tornado, aiohttp or `websockets`. |
| `*.jsonl.status` | `watch`, pytest, the Node helper and the JVM listeners | A start line and, after a clean stop, the line count and checksum of the log |
| `suite.jsonl` | `join` | [Recording layout](any-suite.md#the-layout) |

* The HTTP/1.1 proxy forwards response streams as they arrive. It keeps the body in memory until the answer ends. When a client leaves or stops sending before or during a plain HTTP answer, the API hears it at once, as without a proxy. If the API goes on, the proxy waits up to about one second for the rest. After that or when you stop the proxy, it saves the bytes received so far. Chunk boundaries can change and chunk extensions are dropped. Response trailers reach the client but stay out of the recording.
* The proxy forwards request trailers named in the `Trailer` header. Undeclared trailers are dropped. A WebSocket to a plain HTTP API passes through as raw bytes and leaves one row with status 101. With an HTTPS API, a TLS client or a fault it gets a 501. An unexpected 101 from the service gives a 502. The error names the request.
* The proxy dates each request after reading its headers and before reading its body, even on a reused connection. A large upload, a stream or a slow answer stays with the test running at that time. A client timeout can end the test before the answer arrives. For older files without `sent_ns`, `join` uses `ns`. Record again to correct late answers.
* A test runs from before its first fixture to after its last cleanup. A request just before or after that window belongs to another test if one is running. Otherwise it is unowned. The clock cannot distinguish a background poll from the current test's own request. Stop other callers or keep them off the proxy.
* A request with no answer from the API counts once as unanswered. An owned request keeps its method, target and sent body when available. If the API answered but the proxy could not deliver the answer, the exchange still counts. Its extra error line has `"answered": true` and adds no request.
* If the suite has its own environment without `lesstests`, use the second command printed by `watch`. It points `PYTHONPATH` at the installed plugin folder and loads `-p lesstests_marks`. The file needs only pytest and the standard library. The same command works with `PYTHONPATH=/path/to/lesstests/src/lesstests/suite/plugin` in a checkout.
* Both forms load the plugin explicitly, even with `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set.
* With one port, run the tests one after another. Use `-n 0` to disable pytest-xdist or [give each worker a port](any-suite.md#parallel-recording). The join rejects overlapping tests on one port and tests that end before they start.
* A test's outcome is the worst of its setup, call and teardown.
* Rows of `parametrize` with the same id are told apart by their number, so record again after adding or moving one.
* Keep each log with its `.status` file. Copying only the log skips the completion check, as with older recordings.
* If a log is incomplete or a different recorder left a status file, record again in a fresh folder.
* For another runner, [send test ids to the local control port](control.md) or write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

After joining, [reduce the recording](any-suite.md#reduce) and
[check the pick](commands.md#repair). Run the checks directly against the API.

## Generated ids that pytest cannot select directly

If pytest collects the suite but reports "not found" for a generated node id,
try collecting first and selecting from the finished list. Install the same build
of lesstests in the pytest environment. Keep the original suite arguments.

```bash
lesstests auto --upstream "$PORT" --url-env API --out run \
    --repair 'python -m pytest tests -p lesstests.suite.plugin.lesstests_select --lesstests-file {file} --junitxml={report}' \
    -- python -m pytest tests
```

This plugin runs serially. It refuses missing or repeated ids and restores the
requested order. Collection can run setup for other tests. Each selected test
can generate new requests every time it runs.
