# JavaScript and TypeScript API suites

Use Node 22 and [install lesstests](quick-start.md#install-in-your-project). Install the runner locally.
For a single pick, follow the recording steps below. For [every push](daily.md#other-runners-and-limits),
set `LESSTESTS_SOURCES=1` on the Node recording command before the first run.

## Jest and Supertest in one process

Use this block with Jest 29 or 30, the default runner and a fresh app for every run.
Change the test path once. Run from the project root with the Python environment active.
For a persistent database, add [a reset command](commands.md#repair) and reset before daily too.

```bash
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
export RUNNER=jest
export API_TEST=tests/app.test.js
LESSTESTS_SOURCES=1 node "$JS" "$RUNNER" --in-process run -- "$API_TEST" &&
lesstests join --run run &&
lesstests reduce --recording run/suite.jsonl --out pick &&
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'node "$JS" "$RUNNER" --file {file} --report {report} -- "$API_TEST"' &&
lesstests daily --run run --pick pick --kept checked/repaired.txt --out daily.json &&
node "$JS" "$RUNNER" --daily daily.json -- "$API_TEST"
```

A failed test stops the chain at the Node command, even when the runner hides its
exit code. If all tests finished and only tests failed, continue at `lesstests join`.
The pick uses passing tests with requests. Discard an interrupted run.

For many test files, read how to [keep repair short](#check-the-pick).

Use a new run folder and plan each time. On later pushes, set the three variables and run
only the last line. To run just the finished list, replace `--daily daily.json` there with `--file checked/repaired.txt`.
Give the last line a test directory instead of one file if it should discover new files.
Keep the same path for recording and daily. [Keep the run private](any-suite.md#keep-the-run-private).

## Choose where the server runs

For a separate HTTP server, start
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
  I also ran a small suite with Jest 27 to 30, Mocha 6.2.3 to 12.0.3 and Vitest 1 to 5 on Node 22.23.5,
  and Mocha 11.8.2 on Node 24 and 26.
  The recorder needs Node 22.12 or newer and refuses older versions.
* This records HTTP/1 between a Node client and a server in the same worker, including
  random ports, Supertest 7.3.2, chai-http 5.2.1 and built in fetch. Fastify 5.12.10
  `inject` uses light-my-request 6.8.4 without a socket. Its internal fields can change.
  A test can also write its request to a plain `node:net` socket. That request gets the time it reached the server.
* The time for `join` is when the client started the request. Calls made inside a request
  handler are excluded using its async context. A background job outside that context
  can look like a test. Keep one API per run. Ports are omitted.
* Bodies are copied in memory. If the socket closes after the client finishes sending,
  `join` keeps the sent body with no answer. If the server answers early, the recorder
  keeps its status. A connection that never reaches a server leaves no row.
  Keep the files private.

Keep the `.status` files with the logs. Join checks for an interrupted launcher, a runner killed by a signal or a changed log.
When a runner reports an ordinary exit code, the launcher cannot tell a crash inside a worker from a test failure.
Check the runner output before joining.
If Jest or Vitest fails outside a test, check its output and the snapshots.

The helper turns off the coverage minimum in your Jest or Vitest config, because a part of the suite
cannot reach it. Keep that check in the job that runs the full suite.

### Requests sent straight to a handler

Hono's `app.request` constructs a Request and calls `app.fetch` without a socket.
Add this in the test helper just after creating the app, before sending requests.
Use the same `--in-process` command as above.

```js
if (process.env.LESSTESTS_FETCH) {
  app.fetch = require(process.env.LESSTESTS_FETCH)(app.fetch);
}
```

In an ES module use `createRequire(import.meta.url)` from `node:module` for `require`.
Wrap the function that takes a standard Request and returns a Response or a promise.
For Elysia replace both occurrences of `app.fetch` with `app.handle`. For a Next.js
route, wrap the imported function in the test and call the returned function.
This only covers direct calls through that wrapper. The application needs no change.
I ran Hono 4.13.28, Elysia 1.4.34 and a direct Next.js 16.5.3 route on Node 22.23.5.

The wrapper reads clones and returns the original response. Use finite bodies that
fit in memory. Cloning can buffer streams and affect backpressure. If the handler
throws or rejects, the caller gets the same error. The recorder allows up to 250 ms
for the cloned upload to finish. Use a fresh Request for each call. The wrapper
is active only during recording.

If an upload is locked, used or cut short, the recorder marks it as incomplete.
This can also happen when the server rejects an upload early. The request still
counts, but its partial body adds no fields. Every pick keeps the passing test.
Use a larger budget or `cover` if those tests do not fit. Record again with
complete bodies before using `looks`.

### Bun test

Use Bun 1.5 or newer with Node 22 as the launcher. [Wrap the handler](#requests-sent-straight-to-a-handler)
in your test helper. For Elysia use `app.handle`. Give the launcher the same list of
individual test files on every run. Run in the project root with lesstests installed.

```bash
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
export API_TEST=test/api.test.ts
node "$JS" bun --in-process run -- "$API_TEST" &&
lesstests join --run run &&
lesstests reduce --recording run/suite.jsonl --out pick &&
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'node "$JS" bun --file {file} --report {report} -- "$API_TEST"' &&
node "$JS" bun --file checked/repaired.txt -- "$API_TEST"
```

If Bun completed the suite with a failed test, the chain stops.
Continue at `lesstests join` to pick from the passing tests.

Each file runs in a separate process, one at a time. Bun's `aroundEach` covers the test
and its individual hooks. Keep requests out of shared setup and cleanup. Wait for each
request. Only the last attempt owns traffic. Leave off repeats, shuffle, filters and
`--daily`. Keep the test order and skip conditions fixed between recording and repair.

Bun's JUnit report can give two tests the same name. The helper uses its totals to
check completion. For repair it counts occurrences of each file and nested title,
then calls `context.skip()` before setup for each unwanted test. A pick ending in
`/same@2` runs only the second matching test. A missing id stops repair.

### Jest

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner jest
```

Use Jest 30 with its default test runner. The helper supplies a Node environment,
runs in one process by default and limits concurrent tests to one per worker. Leave out custom test
environments, including per file overrides. Leave out `--outputFile`. The helper uses
the Jest JSON report to check that each test file produced marks.

If the Jest config has several `projects` that run the same test file, record one project at a time.
Pass `-- --selectProjects pets` to every command. The run stops when one file ran in two projects.

### Vitest

For Vitest 4.1 and Supertest with an app object, run from the workspace root with the Python
environment active. This example uses a fresh app and two named Node projects.
Replace both project names in both commands. For one named project use one `--project` flag.
For a single unnamed project omit both flags and their names.

```bash
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
LESSTESTS_SOURCES=1 lesstests auto --in-process --out run --repair -- \
    npx vitest run --project pets --project owners &&
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json &&
node "$JS" vitest --daily daily.json -- --project pets --project owners
```

On later pushes set `JS` again and run only the last line. Keep the same project
filters after `--`. Check the `lesstests:` line for the actual number left out.

For a separate server, start the proxy instead.

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner vitest
```

Use Vitest 4.1 with the Node environment. The helper supplies a test runner inside
each worker, disables parallel files by default and limits concurrency to one per worker.
Select only Node projects. Browser and typecheck projects are unsupported. Named Vitest
projects add the project name to each id. Record them again before using old picks.

### Mocha

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner mocha
```

Use Mocha 6 to 12. The helper turns off parallel mode and supplies a reporter. It waits
for `afterEach` even though Mocha already reported the test result.
Create each test when its file loads. A test that a hook adds later gets no id, so the run stops with its name.

### Node's own test runner

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner node
```

Append `-- test/api.test.js` to the printed command. For a server in the test
process, use `node "$JS" node --in-process run -- test/api.test.js` instead.
Pass the same list of files after `--` for repair. I used Node 22.23.5.

For a TypeScript suite that you run with `tsx --test`, install `tsx` in the project and use its loader in every
Node command, for example `node --import tsx "$JS" node --in-process run -- test/api.test.ts`. The one
command below does the recording, the pick and the repair.

```bash
lesstests auto --in-process --out run --repair -- npx tsx --test test/api.test.ts
```

The helper uses Node's module hooks to load one file at a time in its own
process. Give each test a name. Use serial `test`, `describe`, `it` and awaited
`t.test` calls. Leave out `only` and concurrency. Each part of
the id has an occurrence number so repeated names stay distinct. Only leaves
get marks. Setup in a parent goes to the first child and cleanup to the last.
Keep requests out of module loading since it shares the first test's window.
Create tests outside hooks. Node runs a test from a hook without reporting it, so the helper stops there.

### Deno test

Use Deno 2.4 or newer and Node 22. In your test helper wrap the function that takes a
Request. For a Fresh app the code looks like this.

```ts
import { createRequire } from "node:module"

const wrap = Deno.env.get("LESSTESTS_FETCH")
const handle = wrap ? createRequire(import.meta.url)(wrap)(app.handler()) : app.handler()
const response = await handle(new Request("https://localhost/"))
```

From the project root, with lesstests installed, run the following commands.
Pass the same individual files and options after `--` every time.

```bash
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
export API_TEST=api_test.ts
node "$JS" deno --in-process run -- "$API_TEST" &&
lesstests join --run run &&
lesstests reduce --recording run/suite.jsonl --out pick &&
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'node "$JS" deno --file {file} --report {report} -- "$API_TEST"' &&
node "$JS" deno --file checked/repaired.txt -- "$API_TEST"
```

If Deno completed the suite with a failed test, continue at `lesstests join`
to pick from the passing tests. Discard an interrupted run.

Use named `Deno.test` callbacks. Deno's JUnit report lists steps separately and can
repeat a name. The helper numbers matching parents in registration order and only
registers selected parents for repair. Each `t.step` stays with its parent. A failed
step fails the parent. With `@std/testing/bdd` a nested `describe` and its tests are steps
of the outer suite. Only the last attempt owns traffic. Keep names, order and
ignore conditions fixed. Await all requests. Leave out shared hooks, `only`, repeats,
`Deno.test.each` and daily plans. Files run in separate processes, one at a time.

The launcher grants access to the helper, the pick, `LESSTESTS_*` variables and
the two log paths. Pass `--allow-env=NAME,OTHER` after `--` for additional variables.
For Fresh I needed `DENO_DEPLOYMENT_ID,GITHUB_SHA,CI_COMMIT_SHA`. The other accepted
options are `--no-check`, `--no-lock` and `--node-modules-dir=none`.
[Keep the logs private](any-suite.md#keep-the-run-private).

### Playwright Test

```bash
lesstests watch --listen 7700 --upstream 7701 --out run --runner playwright
```

Use Playwright Test 1.61 or newer (tested with 1.66). Older versions can record but
cannot rerun a list of tests. Set the `baseURL` of the `request` fixture to the proxy. The helper runs one worker and
reads the times of the test and its hooks from that worker. It passes Playwright's
own test ids back through a temporary list for `--last-failed`. Playwright requires
different titles in the same suite.

### Check the pick

For a separate server, stop the proxy. Use the same folder and runner for every step. Set `JS` to the
absolute path of `run.cjs` that `watch` printed. Set `RUNNER` to the name you used.
Point the suite directly at the API and replace `./reset-api` with your reset command.

```bash
# For a separate server only. For an app in the test process, keep JS and RUNNER and start at reduce.
export JS=/path/to/run.cjs RUNNER=jest
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --before './reset-api' --run 'node "$JS" "$RUNNER" --file {file} --report {report}' &&
./reset-api &&
node "$JS" "$RUNNER" --file checked/repaired.txt
```

The last line [runs the finished list](commands.md#run-the-finished-list), also in a CI job.

* To pass runner arguments, append them after `--` to all three Node commands, including the one in `--run`. For example, use `-- tests/api`. Keep the same projects and order for every run. Avoid shuffle, watch mode and options that override the helper.
* With Jest and Vitest, `--file` loads only the test files that the list names. If a test needs something that another file does while it loads, it turns red and repair brings back a test of that file. Every file loads if a named file is gone, if your Jest config or command has its own `filter`, or if you filter Vitest by line. A daily run also loads every file.
* If repair takes long in a suite with many files, add `--scope '#([^/]+)/'` to `lesstests repair` with Jest, Vitest, Mocha, `node:test` or Bun. Each trial then runs only the picked tests of one file. The first and last checks still run the whole list. A test that needs a test of another file stays red. Then run repair again without `--scope`.
* The id holds the runner, file, nested titles and occurrence number or Playwright id. The helper escapes special characters and matches the list exactly. Leave the ids as written. Tests run in the runner's order.
* Marks include hooks around each test. Shared setup goes to the first test that runs and cleanup to the last. For a retried test, only the last attempt owns requests and sets the outcome. Repair counts it as [red](commands.md#how-repair-works) if the full run did not need the retry. Record again if an older Vitest log combined all attempts in one window. Skipped and pending tests stay out of the pool.
* Tests with the same title are told apart by their number, so record again after adding or moving one.
* Wait for all requests in the test or hook that sent them. `join` refuses overlapping test windows on one worker. A request outside all tests, such as a call during collection, stays unowned.
* Use Jest 30.2 or newer for a file with both `test.concurrent` and plain tests. Jest 30.0 and 30.1 run them at the same time, so `join` refuses the recording. Jest 29.7 works.
* A test that timed out can keep running and send more requests. They count for the test that runs at that moment. Give the slow test more time and record again.

### Other JavaScript runners

For an HTTP server use the [control port](control.md) with one test at a time and retries off.

* Cypress users can send `cy.request` to the proxy and keep browser traffic separate.
* With AVA run serially both within files and across files.
* With tap use the control port unless you switch the tests to `node:test`.
* With Jasmine wait for the control port in a serial reporter before starting the next case.
