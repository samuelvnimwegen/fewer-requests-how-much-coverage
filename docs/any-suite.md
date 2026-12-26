# Suites of any framework

Start with the [quick start](quick-start.md) for a working example. This page explains the recording format and how to use your own suite. You need no API description or RESTCov.
For PHPUnit or Pest tests that call the application directly, see [Laravel and Symfony](php.md).

## Keep the run private

Never upload a run folder, raw recordings, runner output or machine readable evidence.
The tool needs exact URLs, bodies and test ids for picking, replay and repair. Base64 is reversible.
Java recordings and RESTCov logs can also contain full headers. Use a private folder even on Unix,
where the tool asks for owner only access to raw data and test lists. Files owned by others can keep wider permissions.
Other runners set their own permissions.

Review `report.md`, `report.html` and `looks.md` before sharing. A cell marked `(hidden)` contains
a labelled credential or repeats a value from a named query, JSON or form field in this recording.
The tool recognises Authorization, Proxy-Authorization, Cookie, Set-Cookie, API-Key, X-API-Key,
password, passwd, secret, clientSecret, token, accessToken, refreshToken, idToken and authToken.
Values with fewer than eight characters, numbers, booleans and credential names only match
a whole command, mode, test id or path segment. Longer values can match inside text.
Case does not matter for field names. Word separators can be hyphens or underscores. Messages also hide labelled
assignments, bearer credentials and URLs with user information. A match can hide harmless text too.
Other names, unlabelled values, arbitrary encodings and output from your own tests can still reveal secrets.
Use dummy credentials and keep secrets out of test names.

## The layout

One JSON lines file. The first line is the head, and every other line is one request.

```json
{"tests": ["tests/test_pets.py::test_add", "tests/test_pets.py::test_get"], "outcomes": {"tests/test_pets.py::test_add": "passed", "tests/test_pets.py::test_get": "failed"}, "unowned": 2, "request_count": 1}
{"test": "tests/test_pets.py::test_add", "method": "POST", "target": "/pets?dryRun=true", "status": 201, "request_body": "eyJuYW1lIjogInJleCJ9", "answer_body": "eyJpZCI6IDF9"}
```

| Field | What it holds |
|---|---|
| `tests` | Every test in run order, once per id. The id must fit on one line. |
| `outcomes` | `passed`, `failed` or `skipped` per test |
| `unowned` | How many answered requests arrived outside all tests. They are counted and not kept. |
| `test` | The test that was running when the proxy received the request |
| `request_count` | The number of request rows that follow. A mismatch stops the reader. Older files without this field still work. |
| `target` | The path and query as sent |
| `request_body`, `answer_body` | The raw bodies in base64. A gzip body may stay compressed. Invalid base64 stops the command. |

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

Use `--service` without `--workers` or `--in-process`. One API description
cannot assign paths to these labels. Omit `--openapi` for named services.
The `looks` replay accepts one API only.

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

## Recording Rails tests

For Rails tests that call the application directly, see [Minitest and RSpec](rails.md).

## Recording a pytest suite

### When the client calls the app directly or uses an aiohttp test server

If the tests call a Python app without opening a socket, record them in the pytest process.
This works with Starlette and FastAPI `TestClient`, HTTPX `ASGITransport` and `WSGITransport`,
Flask and Werkzeug test clients, WebTest `TestApp` and django-webtest, Django `Client` and `AsyncClient`,
Django REST framework `APIClient` and Django Ninja `TestClient` and `TestAsyncClient`.
The same command works with Tornado's default client and a Tornado HTTP server started
in the test process. The server can choose a fresh local port for each test.

The same option records HTTP calls to aiohttp `TestServer` and `RawTestServer`, including
`aiohttp_client` and `aiohttp_server` fixtures. They open real sockets on ports chosen at run time.
The plugin observes the server, so the client can also be a regular HTTP client.

```bash
python -m pytest -p lesstests.suite.plugin --lesstests-in-process run/suite.jsonl
lesstests reduce --recording run/suite.jsonl --out pick
```

This writes the joined layout directly. You can also put the plugin folder on `PYTHONPATH` and
use `-p lesstests_marks` in the suite's environment. Keep the whole plugin folder together.
Use a fresh output file and keep it private. URLs and bodies can hold secrets.

* The test running when the client sends the request owns it, including setup and cleanup.
  Concurrent requests started by one test all belong to it. Wait for background tasks and threads
  before the test ends. A thread that starts a request during the next test gives it to that next test.
  A followed redirect gives another request. Websockets and calls to other network servers are outside this recording.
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
  When recording through the proxy, an interrupted pytest run can leave an incomplete marks log that blocks the join.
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

### When the client uses a network port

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
| `marks.jsonl` | the plugin | One line per test with its id, its start and end time and its outcome |
| `*.jsonl.status` | `watch`, pytest, the Node helper and the JVM listeners | A start line and, after a clean stop, the line count and checksum of the log |
| `suite.jsonl` | `join` | The layout above |

* The HTTP/1.1 proxy forwards response streams as they arrive. It keeps the body in memory until the answer ends. When a client leaves, the proxy waits up to about one second for the rest. After that or when you stop the proxy, it saves the bytes received so far. Chunk boundaries can change and chunk extensions are dropped. Response trailers reach the client but stay out of the recording.
* The proxy forwards request trailers named in the `Trailer` header. Undeclared trailers are dropped. It cannot switch protocols. A WebSocket upgrade request gets a 501 and an unexpected 101 from the service gives a 502. The error names the request.
* The proxy dates each request after reading its headers and before reading its body, even on a reused connection. A large upload, a stream or a slow answer stays with the test running at that time. A client timeout can end the test before the answer arrives. For older files without `sent_ns`, `join` uses `ns`. Record again to correct late answers.
* A test runs from before its first fixture to after its last cleanup. A request just before or after that window belongs to another test if one is running. Otherwise it is unowned. The clock cannot distinguish a background poll from the current test's own request. Stop other callers or keep them off the proxy.
* A request with no answer from the API counts once as unanswered and stays out of the layout. If the API answered but the proxy could not deliver the answer, the exchange still counts. Its extra error line has `"answered": true` and adds no request.
* If the suite has its own environment without `lesstests`, use the second command printed by `watch`. It points `PYTHONPATH` at the installed plugin folder and loads `-p lesstests_marks`. The file needs only pytest and the standard library. The same command works with `PYTHONPATH=/path/to/lesstests/src/lesstests/suite/plugin` in a checkout.
* Both forms load the plugin explicitly, even with `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set.
* With one port, run the tests one after another. Use `-n 0` to disable pytest-xdist or [give each worker a port](#parallel-recording). The join rejects overlapping tests on one port and tests that end before they start.
* A test's outcome is the worst of its setup, call and teardown.
* Keep each log with its `.status` file. Copying only the log skips the completion check, as with older recordings.
* If a log is incomplete or a different recorder left a status file, record again in a fresh folder.
* For another runner, [send test ids to the local control port](control.md) or write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

## Parallel recording

If the suite reads its base URL from `BOOKS_URL`, start the API once on port 7701 and run this command.

```bash
lesstests watch --listen 0 --upstream 7701 --out run --workers 4 --url-env BOOKS_URL
```

Run the printed command in the suite folder. Stop the proxy after the run and use `lesstests join --run run` as usual.

* `--workers 4` opens four free ports on the same host as `--listen`. The main process gets the `--listen` port to itself. Its calls count as outside every test.
* `--url-env` defaults to `API_URL`. Each worker must use its own value, including the port, for every API call. Wait for all calls before ending each test.
* For pytest, install pytest-xdist in the suite environment. The plugin sets the URL before loading the first `conftest.py`. Use local workers and keep the printed worker count. Avoid `--dist=each`, which repeats every test.
* Keep `marks.jsonl.status` with the xdist marks. Join checks the worker results against it. Copying only the marks skips that check.
* Join refuses a test id seen on different workers. A retry on the same worker keeps the last result.
* For Jest or Vitest, add `--runner jest` or `--runner vitest` to `watch`. The helper sets the URL before loading the test file. Read it there or in a test hook. Earlier runner configuration can still see the main URL.
* Each exchange has a `port` and a `worker`. Test marks use the same worker names, `gw0`, `gw1` and so on. The main process has no tests. The joined layout stays the same and lists tests by start time.

Workers share the API, so a change by one worker can affect another test's answer and the items that `reduce` sees.
Run `repair` serially (with `-n 0` for pytest) because it checks one order and cannot reproduce changes made by another worker during a test.

## JavaScript and TypeScript API suites

Install the runner in your project and use Node 22. From the project folder, start
the proxy with the command for your runner below. Point the suite at the
proxy and run the printed command in another terminal. It uses the project's runner
and TypeScript setup. No extra npm package is needed.

### A server in the test process

For Jest, Vitest, Mocha or `node:test` use the same runner settings below and skip the proxy.
From the test project, use a fresh folder and the Python environment with lesstests installed.

```bash
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
export RUNNER=mocha
node "$JS" "$RUNNER" --in-process run -- test/api.js
lesstests join --run run
```

Continue at `reduce` in [Check the pick](#check-the-pick). Use the same test files each time.

* I ran Node 22.23.5 with Mocha 11.8.2, Jest 30 and Vitest 4.1.12.
  Older Node versions can lack the HTTP diagnostics events.
* This records HTTP/1 between a Node client and a server in the same worker, including
  random ports, Supertest 7.3.2, chai-http 5.2.1 and built in fetch. Fastify 5.12.10
  `inject` uses light-my-request 6.8.4 without a socket. Its internal fields can change.
* The time for `join` is when the client started the request. Calls made inside a request
  handler are excluded using its async context. A background job outside that context
  can look like a test. Keep one API per run. Ports are omitted.
* Bodies are copied in memory. An aborted response, a fetch upload cut short by an early
  answer or an unread injection stream can leave an error in `exchanges.jsonl`.
  `join` counts these as unanswered. A connection that never reaches a server leaves no row.
  Keep the files private.

Keep the `.status` files with the logs. Join checks for an interrupted launcher, a runner killed by a signal or a changed log.
When a runner reports an ordinary exit code, the launcher cannot tell a crash inside a worker from a test failure.
Check the runner output before joining.
If Jest or Vitest fails outside a test, check the coverage minimum and snapshots.

### Jest

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner jest
```

Use Jest 30 with its default test runner. The helper supplies a Node environment,
runs in one process by default and limits concurrent tests to one per worker. Leave out custom test
environments, including per file overrides.

### Vitest

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner vitest
```

Use Vitest 4.1 with the Node environment. The helper supplies a test runner inside
each worker, disables parallel files by default and limits concurrency to one per worker.

### Mocha

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner mocha
```

Use Mocha 11. The helper turns off parallel mode and supplies a reporter. It waits
for `afterEach` even though Mocha already reported the test result.

### Node's own test runner

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner node
```

Append `-- test/api.test.js` to the printed command. For a server in the test
process, use `node "$JS" node --in-process run -- test/api.test.js` instead.
Pass the same list of files after `--` for repair. I used Node 22.23.5.

The helper uses Node's module hooks to load one file at a time in its own
process. Give each test a name. Use serial `test`, `describe`, `it` and awaited
`t.test` calls. Leave out `only`, concurrency and other loaders. Each part of
the id has an occurrence number so repeated names stay distinct. Only leaves
get marks. Setup in a parent goes to the first child and cleanup to the last.
Keep requests out of module loading since it shares the first test's window.

### Playwright Test

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner playwright
```

Use Playwright Test with `--last-failed-file` support (tested with 1.66). Set the
`baseURL` of the `request` fixture to the proxy. The helper runs one worker and
reads the times of the test and its hooks from that worker. It passes Playwright's
own test ids back through a temporary list for `--last-failed`. Playwright requires
different titles in the same suite.

### Check the pick

Stop the proxy. Use the same folder and runner for every step. Set `JS` to the
absolute path of `run.cjs` that `watch` printed. Set `RUNNER` to the name you used.
Point the suite directly at the API and replace `./reset-api` with your reset command.

```bash
export JS=/path/to/run.cjs RUNNER=jest
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --before './reset-api' --run 'node "$JS" "$RUNNER" --file {file} --report {report}'
./reset-api
node "$JS" "$RUNNER" --file checked/repaired.txt
```

* To pass runner arguments, append them after `--` to all three Node commands, including the one in `--run`. For example, use `-- tests/api`. Use one project per run and keep the order fixed. Avoid shuffle, watch mode and options that override the helper.
* The id holds the runner, file, nested titles and occurrence number or Playwright id. The helper escapes special characters and matches the list exactly. Leave the ids as written. Tests are still collected and run in the runner's order.
* Marks include hooks around each test. Shared setup goes to the first test that runs and cleanup to the last. Retries keep all their requests and the last outcome. Skipped and pending tests stay out of the pool.
* Wait for all requests in the test or hook that sent them. `join` refuses overlapping test windows on one worker. A request outside all tests, such as a call during collection, stays unowned.

## Recording a Java or Kotlin suite

Use a JDK from 11 onwards and a fresh run folder. Run the suite normally once to cache its jars.
Point the suite at the proxy port and start `watch`,
with `testng` for TestNG 7 or `junit` for JUnit 5 and JUnit 4 through Vintage.

```bash
lesstests watch --runner junit --listen 7700 --upstream 7701 --out run
```

It compiles a listener using the Maven or Gradle cache. Give `--classpath` with the runner jars
if needed. For JUnit include the platform launcher, engine and commons. Run **one** of the
two commands it prints. For example, with Surefire 3.5.2 or Gradle 8.12 the commands look like this.

```bash
LESSTESTS_MARKS="$PWD/run/marks.jsonl" mvn test -DforkCount=1 \
    -Dmaven.test.additionalClasspath="$PWD/run/lesstests.jar" -Djunit.jupiter.execution.parallel.enabled=false
LESSTESTS_MARKS="$PWD/run/marks.jsonl" ./gradlew -I run/lesstests.gradle test --rerun-tasks
```

Run one module and test task at a time. Keep tests, data rows and forks serial.
Keep the `.status` files with the logs so join can spot an interrupted test plan or a changed log.
Each serial fork checks the earlier logs and reads them again at the end. A stop between complete plans cannot be detected.
The listener appends across forks. Never reuse the marks file. Stop `watch` and run
`lesstests join --run run`, then `lesstests reduce --recording run/suite.jsonl --out pick`.
Overlapping windows stop the join. Shared setup and cleanup such as `BeforeAll` and
`AfterAll` stay outside the tests. Each `Class#method` covers all its rows or dynamic tests.
A failed or skipped row keeps the method out of the pool. A retry gets a new window. Tests the runner omits
entirely, such as disabled TestNG methods, leave no mark.

Point the tests back at the API. Reset it before each run with [`--before`](commands.md#repair)
if it keeps state. These Maven commands use the default report folder.

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'mvn clean test -Dmaven.test.failure.ignore=true -Dtest="$(paste -sd, {file})" && cp target/surefire-reports/TEST-*.xml {reports}/'
mvn test -Dtest="$(paste -sd, checked/repaired.txt)"
```

The Gradle script uses `Class.method` filters and writes XML with method names in place of display names.

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'LESSTESTS_TESTS={file} LESSTESTS_REPORTS={reports} ./gradlew -I run/lesstests.gradle test --rerun-tasks'
LESSTESTS_TESTS="$PWD/checked/repaired.txt" ./gradlew -I run/lesstests.gradle test --rerun-tasks
```

The runner decides the order. Use standard XML names that include the method.
Custom display names can prevent a match. Check the report before trusting the pick.

### Java test server ports

A test can pass while calling its own server directly. If `join` shows zero requests
in all three counts, check where the client connects. The listener only marks tests.
For the proxy example above, the server must listen on 7701 and the client must
call 7700. Use two free ports and change both examples to match. Add the options
below to the Maven command that `watch` prints.

**Spring Boot.** In the Spring testing web guide with Boot 4.0.10 and RestTestClient,
`@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)` ignored
`-Dserver.port`. I changed `RANDOM_PORT` to `DEFINED_PORT` and used these options.

```bash
-Dserver.port=7701 '-DargLine=-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts='
```

**Quarkus.** In the getting started example with Quarkus 4.0.2.1 and REST Assured
6.3.0 I needed no project edit.

```bash
-Dquarkus.http.test-port=7701 '-DargLine=-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts='
```

Both examples clear the Java proxy bypass for localhost. Use these settings only
when the test JVM sends plain HTTP to this one API. Other clients in the same JVM
can send traffic to the same proxy, which forwards everything to one server.
Merge the options into an existing `argLine` if needed.

**Micronaut.** In the first application guide with Micronaut Platform 5.2.0 and
Netty HttpClient I found no setting that redirected `@Client("/")`. The [fixed address guide](fixed-address.md) explains how to use Netty CONNECT
for plain HTTP. For a configurable client URL, I changed the annotation to
`@Client("${api.url:/}")` and used these options.

```bash
-Dmicronaut.server.port=7701 -Dapi.url=http://127.0.0.1:7700
```

For direct reruns remove the proxy options and `-Dapi.url`. I used
`-Dserver.port=0` for Spring Boot, `-Dquarkus.http.test-port=0` for Quarkus and
`-Dmicronaut.server.port=-1` for Micronaut.

### Spring Boot without a proxy

I ran Spring Boot 3.5.3 with Spring 6.2.8 on JDK 21. I checked JUnit 5.12.2
and TestNG 7.10.2 with both Maven Surefire 3.5.3 and Gradle 8.12.
Run the tests once to put the jars in the Maven or Gradle cache. Use a fresh
folder and run one of the two commands this prints. For TestNG use `--runner testng`.

```bash
lesstests watch --runner junit --in-process --out run
```

This command exits after building a test agent and the listener in one jar.
The agent uses ASM from Spring Core. With a custom `--classpath` include Spring Core
as well as the runner jars. Keep Surefire's default system class loader. If you already
use `argLine`, add the printed `-javaagent` option to your existing options.
The Gradle init script adds the agent to each test worker when the listener jar
contains it. No project edit is needed with the default setup.

```bash
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

Use the Maven or Gradle repair command above without the agent. Keep tests serial and finish
reading each response in its test.

* MockMvc supplies the result before its default assertions. Async dispatch updates the
  same request. For GET with no query string, I encode the MockMvc parameters as a query.
* WebTestClient works with a controller or a server. The agent reads Spring's own saved
  bytes after the test. A call through MockMvcWebTestClient counts only once.
* I ran REST Assured 5.5.5 on a random port with Apache HttpCore 4.4.16. The agent
  follows each HTTP exchange, including redirects, and copies response bytes as they
  are read. Ordinary calls from the app through Apache HttpClient are excluded.
* A body can be missing or partial for an unread or cancelled stream, a MockMvc multipart
  upload or a request that cannot be read twice. The recorder warns about known gaps
  and sets `incomplete` in `exchanges.jsonl`. Join counts those requests and keeps
  the bytes available. Requests that fail before a result exists can be absent.
* The agent uses internal client methods and fields. If a method it needs is missing,
  it warns and `join` rejects that run. Check counts and warnings on other versions. It holds bodies in memory until the test ends. Keep the files private.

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

A word stays fixed if at least two of its inner child words occur under no
sibling and those words outnumber the ones it shares. For example, `/books`
and `/authors` can both have `/id/1` below them. If only books has
`/title/foo` and `/genre/bar`, the tool keeps `books` even if it saw that
word in a response. This can split one route if the tests use more paths
for one tenant than for others.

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

Both `auto` and `reduce` accept `--openapi` and `--base-path`. With `reduce --looks`,
the recorded checks still use the operations that `looks` verified.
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
  between paths. The printed and saved reports and the `routes` entry in `reduction.json`
  give counts and call numbers for both sources. Call 1 is the first request
  after the head, including calls of tests outside the pool.
* For absolute URLs the tool checks the server host and keeps different origins
  separate. With several origins and no host in the file, it guesses the routes
  of absolute URLs. A path without a host forms its own group. The report warns
  when a match has no host to check. This includes recordings from `watch`.
  Record services separately if they share paths and the recording omits hosts.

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
| `--looks` | Keep every observed check from [looks](commands.md#looks) on this same recording |
| `--report` | Explain the picks and the limits of each percentage budget |
| `--keep` | File of test ids to include in every pick, one per line |
| `--solver-seconds` | Optional positive time limit in seconds for each solver call, unlimited by default |
| `--budgets` | `cover` (the default) to keep every item with as few tests as possible, or percentages of the pool to keep. Each budget needs a distinct label. |

* The pool holds the tests that passed in the recording and own at least one request. A failed or skipped test is never picked, and neither is a test that sent nothing.
* By default `cover` keeps every item a test of the pool reaches with the fewest tests, then the fewest requests. A percentage keeps that share of the pool with the most items, then the fewest requests. Both use the selectors of `select`.
* A pick is made from the recording alone. Nothing here runs the smaller suite, so a kept test can still need a dropped one.

| File in `--out` | What it holds |
|---|---|
| `cover.txt`, `50.txt`, ... | One list per budget, with one test id per line in run order |
| `order.txt` | Every recorded test in run order, which `repair` takes as `--order` |
| `reduction.json` | The size of the suite and the pool, the items per family, and per budget the tests, requests and items it keeps |

If no passing test has a request, `reduce` exits with an error and writes no pick.
It removes pick lists named in the previous `reduction.json`, the order, the summary
and the tool's report. Check the proxy address and the test marks.

When reusing an output folder, `reduce` removes obsolete pick lists named in the previous
`reduction.json` and replaces the previous reduction report. Use a separate folder to keep both runs.

### Limiting solver time

Some sets of overlapping requests take a long time to solve. For example, use
`--solver-seconds 30` to allow each solver call up to 30 seconds. This is
separate from any limit on running tests. A cover can need two calls, one
for the fewest tests and one for the fewest requests. Each percentage and
its optional report can start more calls. The whole command can take longer.

If time runs out, `reduce` checks that the cover it found still keeps every
item. The terminal, `reduction.md`, `reduction.json` and any requested report
show the number it found and a lower bound. For example, 33 tests found and
at least 25 needed means the actual minimum could be anywhere from 25 to 33.
If the bounds agree, the size is known but a different cover may need fewer
requests. A timed pick can differ between machines or between runs.

When no cover is found in time, or a percentage pick cannot be proven, the
command stops without writing new lists. A report shows an unproven limit
as Unknown and uses `null` in `limits.json`. Without a time limit, both
cover objectives must finish before the command writes the cover.

### Keep observed checks

After [looks](commands.md#looks) has run, give its JSON file to `reduce`.

```bash
lesstests reduce --recording run/suite.jsonl --looks observed/looks.json --out checked-pick --report
```

The file must come from the exact recording. A check is the operation, original status,
command query value, JSON path and change that made one test fail. A wrong value and a missing
field count separately. If two tests notice the same change, keeping either one is enough.
The answer number and actual values do not count. Two tests can check different values at the same path.

With `--looks`, every pick keeps every observed check. A percentage still maximizes the other
items within the budget. If the checks cannot fit, use a larger percentage or `cover`.
The report counts observed checks as their own family. Minimum losses consider each family
alone, without requiring the other families. Read `looks.md` for tests and changes that could
not be judged. An untried change adds no item. Without `--looks`, only traffic counts as before.

### Keep specific tests

Put exact ids from `order.txt` in a separate file such as `must.txt`. For
example, you may always want a test that caught a billing bug. Use one id per
line. Blank lines are ignored and duplicates count once.

```bash
lesstests reduce --recording run/suite.jsonl --keep must.txt --out pick --budgets cover 50 --report
```

The cover uses the fewest additional tests needed for the items the listed
tests leave open. A percentage counts the listed tests inside its budget and
fills the remaining places for the most coverage. With `--looks`, a check
covered by a listed test needs no extra place. Both break ties by the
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

### How stable is a pick?

A second recording can keep different tests even when the item counts stay the same.
For example, an optional answer field may appear in a different test. To check a pick,
record twice from the same starting state and compare the test ids in both `cover.txt` files.

## Shared login

The first test to run a shared login gets credit for its request and items,
so the login can move to another test in a pick and cause more requests than the table shows.

I ran two tests against an API that refused requests without a login. The cover and the 50%
pick each passed twice. Setup outside all tests adds to `unowned` and contributes no items.

| Recording | Where the login counted | Pick passed |
|---|---|---|
| pytest session fixture | First test using it | Yes |
| pytest module fixture | First test using it in the module | Yes |
| Jest `beforeAll` | First test in the group | Yes |
| Jest `globalSetup` | Outside all tests | Yes |
| JUnit `@BeforeAll` | Outside all tests | Yes |
| Control port, login before `/start` | Outside all tests | Yes |
| Postman collection script that logs in once | First request item | Yes |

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
