# Suites of any framework

Start with the [quick start](quick-start.md) for a working example. This page explains the recording format and how to use your own suite. You need no API description or RESTCov.

## Keep the run private

Never upload a run folder, raw recordings, runner output or machine readable evidence.
The tool needs exact URLs, bodies and test ids for picking, replay and repair. Base64 is reversible.
Java recordings and RESTCov logs can also contain full headers. Use a private folder even on Unix,
where the tool requests owner access only for raw HTTP files. Files owned by others can keep wider permissions.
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
* The tests must run one after another. Disable pytest-xdist workers with `-n 0` when recording. The plugin refuses distributed runs because workers would write the same file. The join rejects overlapping test times and tests that end before they start.
* A test's outcome is the worst of its setup, call and teardown.
* For another runner, write `marks.jsonl` yourself. Each line is `{"test": ..., "start_ns": ..., "end_ns": ..., "outcome": "passed"}` with times from `time.time_ns()` or the same clock in another language.

## JavaScript and TypeScript API suites

Install the runner in your project and use Node 22. From the project folder, start
the proxy with the command for your runner below. Point the suite at the
proxy and run the printed command in another terminal. It uses the project's runner
and TypeScript setup. No extra npm package is needed.

### Jest

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner jest
```

Use Jest 30 with its default test runner. The helper supplies a Node environment,
runs in one process and limits concurrent tests to one. Leave out custom test
environments, including per file overrides.

### Vitest

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner vitest
```

Use Vitest 4.1 with the Node environment. The helper supplies a test runner inside
each worker, disables parallel files and limits concurrency to one.

### Mocha

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner mocha
```

Use Mocha 11. The helper turns off parallel mode and supplies a reporter. It waits
for `afterEach` even though Mocha already reported the test result.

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
* Wait for all requests in the test or hook that sent them. `join` refuses overlapping test windows. A request outside all tests, such as a call during collection, stays unowned.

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
| `--looks` | Keep every observed check from [looks](commands.md#looks) on this same recording |
| `--report` | Explain the picks and the limits of each percentage budget |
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
Keep the reports private. They can include test ids, routes, field names and
command or mode values.
