# Suites of any framework

Start with the [quick start](quick-start.md) for a working example. This page explains the recording format and how to use your own suite. You need no API description or RESTCov.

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
Nested names such as `user[password]`, `token[0]` and `user.password` count too.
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
| `unanswered` | How many requests had no answer, including ones without a known owner or target. Older files may omit this count. |
| `status` | The HTTP status or `null` if no answer came back. A null status has an empty answer body. With 101 the call became a WebSocket. Its messages are not recorded and every pick keeps the passing test. |
| `incomplete_upload` | Optional. If true, the recorder could not copy the full upload. The request body is empty and every pick keeps the passing test. |
| `test` | The test that was running when the proxy received the request |
| `request_count` | The number of request rows that follow. A mismatch stops the reader. Older files without this field still work. |
| `target` | The path and query as sent |
| `service` | Optional name of the API in a run with several APIs |
| `request_body`, `answer_body` | The raw bodies in base64. A gzip body may stay compressed. Invalid base64 stops the command. |
| `codings` | Optional pair of fixed labels for the request and response. An empty label means no declared coding. |

The proxy records coding labels without changing `Accept-Encoding`. HTTPX, Werkzeug and Django test clients
can also save labels when the transport exposes them. The file keeps the original body bytes.
For `br`, install the optional `Brotli` package with bounded decoding support in the tool's environment.
The reader accepts complete Brotli streams up to 8 MiB after decompression. It never guesses Brotli on older files.
It still recognizes gzip by its signature on files without labels.

If a coding is unknown or decoding fails, both readers use valid UTF-8 bytes as they are.
A nonempty body with a known but unreadable coding adds no field items. The summary and `reduction.json`
count such bodies by label, including `deflate`, `zstd`, `stacked` for several codings and `other` for unknown ones.
This count cannot identify an encoding the recorder never saw.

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

Use `--service` without `--workers`. One API description
cannot assign paths to these labels. Omit `--openapi` for named services.
The `looks` replay accepts one API only.

## Links to the real address

The proxy passes links on unchanged. If the API sends a link with its own address,
such as `Location: http://localhost:7701/pets/1`, a test that follows it skips the proxy.
That call is missing from the recording. `watch` warns once about such links in
headers and in plain, gzip or deflate bodies. Let the API build its links from the
Host header, set its public address to the proxy, or use the
[proxy settings](fixed-address.md). A client that follows those settings sends every call through the proxy.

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

## What the proxy cannot pass on

A test should see the same through the proxy as without it. These cases differ.
Each call that fails has a row with an `error` in `run/exchanges.jsonl`.

* **Dropped connections.** If the API hangs up before its answer or early in it, the test gets a 502
  and no broken connection. A test that expects a connection error can then fail.
* **A server that still starts.** The proxy answers 502 while nothing listens on the port yet. A helper that
  waits for any answer then goes on too early. Let it wait for a status other than 502.
* **WebSocket and HTTP/2.** A WebSocket passes through unchanged and its messages are not recorded.
  It gets a 501 if the API uses HTTPS. Every other call stays on HTTP/1.1.
* **Very large headers.** The proxy refuses over 100 headers or one line over 64 KB. A request gets a 4xx
  and such an answer becomes a 502.
* **Other transfer codings.** The proxy reads `Transfer-Encoding: chunked` only. Anything else gets a 400.
* **Uploads to an HTTPS API.** The proxy sends an upload on once it is complete, and it answers
  `Expect: 100-continue` itself. The API cannot refuse the upload early.
* **Trailers without a notice.** The proxy drops a trailer field of an upload if no `Trailer` header names it.
* **Tests that stop waiting on an HTTPS API.** The API does not notice that the test left before the answer
  starts. During the answer it hears that about a second later. An API over plain HTTP hears it at once.
* **APIs that break HTTP rules.** The proxy can repair an answer that a strict client refuses, such as a
  `100 Continue` that nobody asked for. Such a test fails without the proxy and passes with it.

Record tests about these cases without the proxy, or keep them with `--keep`.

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
| `exchanges.jsonl` | `watch` | The request time `sent_ns` and the answer or error time `ns`, in nanoseconds. No headers. |
| `marks.jsonl` | the plugin | One line per test with its id, its start and end time and its outcome. |
| `*.jsonl.status` | `watch` and pytest | A start line and, after a clean stop, the line count and checksum of the log |
| `suite.jsonl` | `join` | [Recording layout](#the-layout) |

* The HTTP/1.1 proxy forwards response streams as they arrive. It keeps the body in memory until the answer ends. When a client leaves or stops sending before or during a plain HTTP answer, the API hears it at once, as without a proxy. If the API goes on, the proxy waits up to about one second for the rest. After that or when you stop the proxy, it saves the bytes received so far. Chunk boundaries can change and chunk extensions are dropped. Response trailers reach the client but stay out of the recording.
* The proxy forwards request trailers named in the `Trailer` header. Undeclared trailers are dropped. A WebSocket to a plain HTTP API passes through as raw bytes and leaves one row with status 101. With an HTTPS API, a TLS client or a fault it gets a 501. An unexpected 101 from the service gives a 502. The error names the request.
* The proxy dates each request after reading its headers and before reading its body, even on a reused connection. A large upload, a stream or a slow answer stays with the test running at that time. A client timeout can end the test before the answer arrives. For older files without `sent_ns`, `join` uses `ns`. Record again to correct late answers.
* A test runs from before its first fixture to after its last cleanup. A request just before or after that window belongs to another test if one is running. Otherwise it is unowned. The clock cannot distinguish a background poll from the current test's own request. Stop other callers or keep them off the proxy.
* A request with no answer from the API counts once as unanswered. An owned request keeps its method, target and sent body when available. If the API answered but the proxy could not deliver the answer, the exchange still counts. Its extra error line has `"answered": true` and adds no request.
* If the suite has its own environment without `lesstests`, use the second command printed by `watch`. It points `PYTHONPATH` at the installed plugin folder and loads `-p lesstests_marks`. The file needs only pytest and the standard library. The same command works with `PYTHONPATH=/path/to/lesstests/src/lesstests/suite/plugin` in a checkout.
* Both forms load the plugin explicitly, even with `PYTEST_DISABLE_PLUGIN_AUTOLOAD` set.
* With one port, run the tests one after another. Use `-n 0` to disable pytest-xdist or [give each worker a port](#parallel-recording). The join rejects overlapping tests on one port and tests that end before they start.
* A test's outcome is the worst of its setup, call and teardown.
* Rows of `parametrize` with the same id are told apart by their number, so record again after adding or moving one.
* Keep each log with its `.status` file. Copying only the log skips the completion check, as with older recordings.
* If a log is incomplete or a different recorder left a status file, record again in a fresh folder.
* For another runner, [send test ids to the local control port](control.md) or write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

After joining, [reduce the recording](#reduce) and
[check the pick](commands.md#repair). Run the checks directly against the API.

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
* Each exchange has a `port` and a `worker`. Test marks use the same worker names, `gw0`, `gw1` and so on. The main process has no tests. The joined layout stays the same and lists tests by start time.

Workers share the API, so a change by one worker can affect another test's answer and the items that `reduce` sees.
Run `repair` serially (with `-n 0` for pytest) because it checks one order and cannot reproduce changes made by another worker during a test.

## The items

Every item starts with the name of its family.

| Family | One item means |
|---|---|
| `operation` | A test called one operation, like `GET /pets/{id}` |
| `status` | One HTTP status or `no answer` per operation |
| `parameter` | One query name per operation, even for a missing or empty value, counted once across repeats. |
| `answer` | One JSON leaf or XML path per operation in the answer body. |
| `commands` | Each distinct nonempty value of the exact query name `command` on an operation, including repeated parameters. |
| `modes` | Each qualifying request value at a JSON path or URL encoded field on an operation with 2 to 12 distinct qualifying values at that path across the recording. |
| `fields` | One JSON leaf, XML path or form field name per operation in the request body. |
| `readbacks` | One field per collection when a successful POST returns an integer `resourceId` and a later successful GET of that child in the same test returns the same top level field as the POST request, with the same type and value. |

When a test owns a request with a known method and target, a missing answer
still counts for the operation, query and recorded request fields. A full cover
keeps at least one passing test for each such operation with `no answer`.
A 502 from the API is an answer. A 502 that the proxy sends because it could
not reach the API is not. A file made by an older version can hold only a count
of these calls. Record again to give them items.
`gaps` gives no credit for a response, even a default one.
`looks` leaves out every test with a request that has no answer and names them in `looks.md`.
If a test gives up on a call that the API still answers, the row can hold that answer as if the test had read it.

The first four stand in for what RESTCov reads from an API description.
The last four also appear in [select with traffic](commands.md#selecting-the-fewest-tests).

A leaf is a scalar, including null, or an empty array or object. The root alone never counts.
Array positions share a path. For example, `{"rows":[{"id":1},{"id":2}]}` adds only `.rows[].id`.
JSON can be UTF-8, UTF-16 or UTF-32. `NaN` and `Infinity` are read as numbers.

For XML, `reduce` counts element paths below the root and attribute names, such as `xml:/pets/pet/@id`.
Repeated siblings share a path. Namespace URIs distinguish names even when two documents use the same prefix.
Element text and attribute values stay out. HAL JSON follows the JSON rules and HAL XML follows the XML rules.
The format is inferred from the bytes. The reader skips HTML documents, malformed XML and any document with a DOCTYPE.
It also skips bodies over 1 MiB after decompression, trees over 64 levels, paths over 4096 characters
or more than 2,097,152 characters of paths in total. The separate `answers` command still compares XML as one value.

A boolean qualifies as a mode at any field. All integers and strings of at most 63 characters
also qualify for names ending in `type`, `method`, `strategy`, `strategyCode`, `rule`,
`frequency`, `calculation` or `enabled`, ignoring case. A value in an array uses the name of the field that holds the array.

For URL encoded requests, `reduce` decodes UTF-8 names and values, including repeated pairs and empty values.
Values stay strings, so `type=1` follows the same mode rule as `{"type":"1"}`. A spelling like `true` stays a string.
Names use the same path escaping as JSON. With no media header, a plain text body like `a=b` can also look like a form.
The reader needs complete percent escapes and named pairs, with at most 4096 pairs and 8 MiB of encoded data.
Characters such as `@`, `:` and `/` can stand raw in a value, as in `email=a@b.com` from `curl -d`. Each name must then
look like a field name, such as `user[email]`, and only a URL, a path or JSON can hold another `=`.
A body with a raw space or line break adds no fields, because `name=John Doe` can also be a line of a log.
Encode the space to count it. A body that is one padded base64 text is no form either.

For multipart forms it counts the name of each field and adds a path like `.photo[file]` for a file upload.
File names, contents and other multipart values add no items. The recording still contains raw bytes, so keep it private.
The first boundary can follow up to 1 KiB of preamble ending in CRLF.
The reader expects CRLF boundaries, a closing delimiter and at most 1024 parts with up to 8 KiB of headers per part.

For a readback, both statuses must be in the 200s. The POST path must not end in a numeric id.
The GET path must be the collection path followed by the returned id. A successful POST, PUT,
PATCH or DELETE on that child before the GET ends the match. Null, objects and arrays
do not match. Integers and decimals count as different types, so `1` does not match `1.0`.
Both bodies must be JSON. A final slash and the query do not matter here. If a test gets the same id twice
from one collection, reads after the second POST do not match. The collection is the POST path with each number
replaced, so `/owners/1/pets` and `/owners/2/pets` are one collection. Learned names and UUIDs stay apart.

### Operations without a description

An operation is the method plus a route shape learned from the whole recording. A path segment becomes a variable when one of these holds:

1. It is an integer (including negative numbers), a UUID or a token of ten or more ASCII letters, digits, hyphens or underscores with at least one letter and one digit. These three kinds have separate shapes, distinct from learned names.
2. Its text occurred as a query value or JSON string value of at least three characters in a request or answer. This evidence does not count if the text occurs under three different prefixes that have the same learned shape.
3. It shares an inner child with a sibling, like `/collections/a/points/scroll` and `/collections/b/points/scroll`. The shared child must be a word. An id under both, as in `/pets/1/tags` and `/owners/2/pets`, does not count.
   Neither does text that occurred as a value, as in `/jobs/DEFAULT/a` and `/triggers/DEFAULT/b` with `"group": "DEFAULT"` in an answer.
   If no recorded value shows that, the two still count as one operation. Give `--openapi` to be sure.

For rule 2, the tool groups integers, UUIDs and mixed tokens before it counts prefixes,
but counts different names separately before replacing them with `{name}`.
For example, `/a/search`, `/b/search` and `/c/search` have different parent shapes.
If the answers contain both `search` and `blue` as values, `/a/search` and `/a/blue`
can therefore become the same operation and the pick can drop the search test.

A word stays fixed if at least two of its inner child words occur under no
sibling and those words outnumber the ones it shares. For example, `/books`
and `/authors` can both have `/id/1` below them. If only books has
`/title/foo` and `/genre/bar`, the tool keeps `books` even if it saw that
word in a response. This can split one route if the tests use more paths
for one tenant than for others.

A shared lookup path alone does not turn a collection into a variable if the recording
shows a POST that returned 201 at that collection and a call that ends at a direct child
with a number, UUID or mixed token. Both need the same path, apart from ids. A call that goes deeper,
like `/books/1/pages`, is no item call. For example, `/books/slug/abc` and `/authors/slug/xyz` can stay
separate when both collections show creation and item calls. A name seen as a value
can still group. This rule can split a real variable if a tenant name itself has both
kinds of calls. It only protects the collection word, so creating issues under
`/projects/a/issues` and `/projects/b/issues` still allows the project names to group.

Version markers such as `v1`, `v2.0` and `v3beta1` and the word just before them stay fixed. This keeps `/users/v1` and `/books/v1` separate. It can split a route if the word before the version is a tenant name.

Without `--openapi` the host and port of an absolute URL are ignored, so all of them count as one API.
[Record with service names](#recording-several-apis-in-one-run) to keep two APIs apart.

The tool splits the path before decoding each segment. It keeps empty segments, including a final slash, so `/files/a%2Fb`, `/files/a/b` and `/files/a/b/` stay distinct.

The rule works from the root down, so a variable found at one depth shapes the parents below it. It can both merge two operations and split one. It is a guess from traffic, so read the operations it names before trusting a pick on a new suite.

### Operations from a description

```bash
lesstests reduce --recording run/suite.jsonl --openapi openapi.json --out pick
```

Both `auto` and `reduce` accept `--openapi` and `--base-path`. With `reduce --looks`,
the recorded checks still use the operations that `looks` verified.
Give `--openapi` a local OpenAPI 3 or Swagger 2 file in JSON or YAML.
For `auto`, `reduce`, `gaps` and `why` you can also give a loopback URL.

```bash
lesstests auto --upstream 8000 --openapi /openapi.json --out run -- python -m pytest tests
lesstests gaps --recording run/suite.jsonl --openapi http://127.0.0.1:8000/openapi.json
```

With `auto --upstream`, an absolute path that does not exist on disk means a path
on that server. Existing files take precedence. The tool fetches the description
before the suite starts. It accepts HTTP or HTTPS on localhost, 127.x.x.x or
`[::1]`, with no redirects, an 8 MiB limit and a ten second socket timeout.
It prints the private snapshot path beside the recording (the first recording
for a combined pick). Repeat the same URL with the same recording to reuse
those bytes offline, or pass the printed file directly. Use a fresh run folder
to fetch a changed description. No description is fetched by default.

The tool uses
the paths and methods in the file. It does not check parameter types or follow
links to other path definitions. The other items still come from the recording.

* A fixed path like `/pets/findByStatus` wins over `/pets/{id}`. Among templates,
  more fixed text wins, then fewer variables. Each variable needs at least one
  character. A segment can hold several, as in `/files/{name}.{ext}`.
  An encoded slash stays in its segment and a final slash counts.
* The server path or Swagger `basePath` must match too. Server variables use their
  defaults. Use `--base-path /api/v2` to replace the prefix, or `--base-path /` to
  clear it. For example, use the latter if a proxy removed the prefix.
* Some descriptions use different parameter names for the same template, like
  `GET /pets/{name}` and `DELETE /pets/{id}`. The tool uses the declaration
  with the requested method when exactly one fits. If that method appears
  under both names, it keeps the guess.
* The tool keeps the guess for a missing method, a path it cannot match or a tie
  between different templates. The printed and saved reports and the `routes` entry in `reduction.json`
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

`api.yaml` stands for the OpenAPI file of the project. Without one, use the URL of the running API.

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
and test ids. Inline path and operation definitions and external parameter
references before running `gaps`. It never opens linked files. If a method
points to a separate file, `reduce` can still use the method and path in the
main file. `gaps` needs the operation itself to count its parameters and statuses.
A gap shows missing traffic. It says nothing about what the tests assert.

## reduce

```bash
lesstests reduce --recording runs/meili/suite.jsonl --out runs/meili/reduced --budgets cover 50 25
```

For 60 percent use `--budgets 60` or `--budgets 60%`. A number below 1 such as
`0.6` still means 0.6 percent. The tool prints a reminder and keeps that budget.

| Option | What it does |
|---|---|
| `--recording` | A suite recording in the layout above |
| `--out` | The folder for the pick lists |
| `--openapi` | Optional OpenAPI 3 or Swagger 2 file or loopback URL |
| `--base-path` | Replace the server path from `--openapi` |
| `--looks` | Keep every observed check from [looks](commands.md#looks) on this same recording |
| `--report` | Explain the picks and the limits of each percentage budget |
| `--keep` | File of test ids to include in every pick, one per line |
| `--solver-seconds` | Optional positive time limit in seconds for each solver call, unlimited by default |
| `--budgets` | `cover` (the default) to keep every item with as few tests as possible, or percentages of the pool to keep. Each budget needs a distinct label. |

* The pool holds the tests that passed in the recording and own at least one request. A failed or skipped test is never picked, and neither is a test that sent nothing.
* By default `cover` keeps every item a test of the pool reaches with the fewest tests, then the fewest requests. A percentage keeps that share of the pool with the most items, then the fewest requests. The number of tests is rounded to the nearest whole number, with halves up and at least one test.
  For example, 50 percent of 5 tests keeps 3 and 25 percent of 5 keeps 1. Both use the selectors of `select`.
* A percentage below the size of `cover` leaves items out. There is no proof that such a short list finds more faults than a random list of the same size. Use `cover` if you can.
* A pick is made from the recording alone. Nothing here runs the smaller suite, so a kept test can still need a dropped one.

| File in `--out` | What it holds |
|---|---|
| `cover.txt`, `50.txt`, ... | One list per budget, with one test id per line in run order |
| `order.txt` | Every recorded test in run order, which `repair` takes as `--order` |
| `reduction.json` | The size of the suite and the pool, the items per family, and per budget the tests, requests and items it keeps. `not_passed` counts failed and skipped tests, `no_requests` counts passing tests without requests and `unreadable` counts bodies per coding that could not be decoded. |

### Reduce parts together

```bash
lesstests reduce --recording first/suite.jsonl --recording second/suite.jsonl --same-api --out picks
```

Repeat `--recording` in part order and use a new or empty folder. Each test id must be unique across all parts.
The tool learns routes and applies each budget to the whole pool. Give each runner its own `part-1/cover.txt`,
`part-2/cover.txt` and so on under `picks`. Each folder also has its own order and requested budgets.
Skip the runner for an empty list. Rerun the others to check that no setup was lost.
For unnamed calls, use `--same-api` only if all parts test one API. The files usually omit the host.
For different APIs, record every call with a service name and use the same name for the same API in every part.
Outside and unanswered counts add up. Older files omit unanswered counts and contribute zero.
Observed checks (`--looks`) need a single recording.

If a percentage is too small for the tests or checks that must stay, `reduce` writes the other picks and
exits with code 2. It names the budget and the reason, also in the reports and as `missing_picks`
in `reduction.json`. A list of that budget from an earlier run is removed. `cover` always fits.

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

If a timed cover has more tests than its lower bound, `reduce` tries one
greedy pass after the solver stops. It takes the test with the most new
items each time, then removes redundant tests in reverse order. It uses
this list only if it keeps every item with fewer tests and no more requests.
The list is still marked as not proven smallest. This pass takes extra time
outside the solver limit. A proven cover skips it.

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

An empty list or an unknown id stops the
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

```bash
diff <(sort run/pick/cover.txt) <(sort second/pick/cover.txt)
```

Do not give both recordings to one `reduce`. Several `--recording` options are for
[parts with different tests](#reduce-parts-together).

## Shared login

The first test to run a shared login gets credit for its request and items,
so the login can move to another test in a pick and cause more requests than the table shows.

I ran two tests against an API that refused requests without a login. The cover and the 50%
pick each passed twice. See how [calls outside tests](#the-layout) count.

| Recording | Where the login counted | Pick passed |
|---|---|---|
| pytest session fixture | First test using it | Yes |
| pytest module fixture | First test using it in the module | Yes |
| Control port, login before `/start` | Outside all tests | Yes |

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

To see which operations and statuses disappear when you keep 60 percent of the
passing tests with requests, give the report your API description.

```bash
lesstests reduce --recording run/suite.jsonl --openapi api.yaml --out pick --budgets 60 --report
```

Open **Items missing from this pick** under **Pick at 60%** in `pick/report.html`
or `pick/report.md`. The same list is in `pick/limits.json` under `60%`, then
`lost_items`. Losing `GET /pets/{id}` with status 404 can still leave a test that
gets 200 on that route. Losing the operation means no kept test calls it.
The report uses the actual status codes from the recording, even for a
`default` or `4XX` response. It includes guessed routes when no description
matches. Items no passing test reached cannot appear as losses.

These extra calculations can take time on large suites. They need no new test
run. `limits.json` holds the same counts per percentage and the missing items.
It holds an empty object when only the cover is requested.
Keep the reports private. They can include test ids, routes, field names and
command or mode values.
