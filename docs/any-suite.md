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

See [pytest with a local server or an in-process client](pytest.md).
For other runners, [choose a guide](README.md#what-do-you-use).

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

See [Node runners and servers in the test process](javascript.md).

## Recording a Java or Kotlin suite

See [JUnit, TestNG and Spring clients](jvm.md).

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
