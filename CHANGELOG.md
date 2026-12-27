# Changelog

## 1.1.0 (unreleased)

[Upgrade from 1.0.0](docs/upgrade.md) and compare the new pick with your old one before you switch.

### The same recording can give a different pick

* **Routes are kept apart better.** API versions, encoded slashes, final slashes and collections that share a lookup path no longer fall together. The same holds for two resources with one group name below them, such as `/jobs/DEFAULT/a` and `/triggers/DEFAULT/b`, if an answer shows that name as a value. A list can grow.
* **More of a request counts.** XML elements and attributes, form fields and file uploads are items now, also when a form holds raw characters such as `@`. JSON fields already counted.
* **Percentage picks are exact.** The tool solves each budget fully. Two lists of the same size can still tie.
* **Some tests always stay.** A passing test stays in every pick when one of its requests could not be recorded in full, such as a cut upload or a TLS tunnel through the proxy. A test that opens a WebSocket also stays, because the recording does not hold its messages. With pytest and Node this also holds for most WebSockets that go around the proxy. If a budget is too small for these tests, the other picks are still written and the exit code is 2.

A new recording can also differ from an old one.

* A request that got no answer counts for its operation, so a full cover keeps a test for it.
* `watch` records calls with any method, such as `LIST` or `PROPFIND`, and calls that it cannot pass on.
* A slow answer belongs to the test that sent the request. When a test is retried, only its last attempt counts.

### Recordings and lists that are refused now

* `join` refuses a run that stopped early, a damaged log, overlapping tests and a system clock that moved back. Record the full suite again in a fresh folder.
* `reduce` exits with code 1 if no passing test has a request. It exits with code 2 for a test id that is listed twice, a body that is not valid base64 or two budgets with the same label, such as `50 50`.
* `repair` exits with code 1 if the list is red or not fully checked. It also refuses a run whose command fails although all tests passed, for example because of a coverage limit, and it stops when the command also runs tests that are not in the list.
* `watch` moves an old `suite.jsonl` out of the way when it starts, so `reduce` cannot use it by mistake. Run `join` again.

### New

* `lesstests coverage` reports the coverage of all saved traffic next to that of the tests with a verdict, and saves both in `coverage/coverage-comparison.json`.
* `lesstests auto` records, picks and checks a suite in one command. It knows pytest, Jest, Vitest, Mocha, Node's own runner, Playwright, JUnit, TestNG, Maven, Gradle, PHPUnit, Pest, Rails, Go, .NET, Phoenix, Rust, Robot Framework and Behave.
* Tests that call the app directly need no proxy. This works for the test clients of FastAPI, Litestar, Flask, Django, aiohttp, Tornado, Spring, Ktor, Laravel, Symfony, Rails, Rack::Test, Phoenix, ASP.NET Core, axum, Actix Web, Go and Node.
* `watch --runner scalatest` records [ScalaTest under sbt](docs/jvm.md#scalatest-with-sbt), also route tests of Akka HTTP and Pekko HTTP that open no port. `join` warns about requests of Kotest and MUnit tests, which it cannot select.
* Older versions work too, from Jest 27, Mocha 6, Behave 1.2.6, Robot Framework 5 and .NET 8. The pytest plugin also works in the environment of a suite with Python 3.10 and pytest 7.
* There are guides for [Bun and Deno](docs/javascript.md), [Karate](docs/karate.md), [Hurl](docs/hurl.md), [containers](docs/containers.md) and [other REST test tools](docs/rest-tools.md). Any other runner can use the [control port](docs/control.md).
* With Jest and Vitest, `repair` loads only the test files of your list, so a check of a large suite takes [much less time](docs/javascript.md#check-the-pick).
* The guides show how to [run the finished list](docs/commands.md#run-the-finished-list), also in a CI job.
* `postman` runs a Postman collection and exports a smaller one. `har` reads a HAR file.
* `watch` can record several APIs, parallel workers and an HTTPS API. It lets WebSockets through and notes that they opened.
* `daily` makes a [plan for every push](docs/daily.md). New tests and tests with detected changes still run. A change in a test helper, a data file, the settings of the runner or a build or lock file of Maven or Gradle brings tests back too. `daily --check` says when to record again. The guide starts with [when a daily run is worth it](docs/daily.md#is-it-worth-it-for-your-suite). With `--rotate 7` each left out test runs on one of every 7 workdays.
* `reduce` can read [routes from an OpenAPI file](docs/any-suite.md#operations-from-a-description), keep named tests with `--keep`, combine recordings of one API with `--same-api` and explain the pick with `--report`.
* `why` shows which kept tests cover a test. `gaps` lists documented operations that the suite missed. `looks` finds which changed answers make a test fail.
* The Java study commands gained `rerun`, `compare`, `boundary` and `known-bugs`.

### Fixed

* `repair` could call a list green when the command also ran the tests that the list leaves out, for example because of a path in the pytest `addopts`. It now stops and names such a test.
* `repair` could call a list green when a test passed only on a retry. Such a test now counts as red with every runner, unless the full run needed a retry there too. With your own `--run` command the report has to show the earlier attempt.
* A test sees nearly the same through the proxy as without it. Streams and large uploads go on while they arrive, slow answers have no limit of 60 seconds, and paths, body lengths, trailers and early answers stay as they were. Over HTTP the API also hears at once when a client gives up on a call. IPv6 works too. The guide lists [what it still cannot pass on](docs/any-suite.md#what-the-proxy-cannot-pass-on).
* `watch` warns when an answer links to the real address of the API, because a test that follows the link skips the proxy.
* `repair` can check a pick of thousands of pytest tests. The command was too long for Linux before.
* `repair` stops after one repeat when a run says nothing about a missing test, for example when the test command does not exist or a coverage limit fails. It prints the reason and names each run that did not count, also in the last line.
* `repair` prints a line when a run takes longer than the tests of the recording did, and at least a minute. A connection that stays open can keep a runner waiting forever. With Jest, Mocha and `node:test`, an open server no longer does. For an open client connection, `repair` looks for the test that closes it.
* `repair` can find a dropped test whose absence makes the whole test process crash. It first tries tests from the same file or class.
* `repair` prints a line when the runner uses another order than the list and when no `--before` command resets the API.
* When a time limit, a cancelled CI job or a closed terminal ends `repair`, the test command ends too, also right after its start.
* The table of `repair` stays readable when a test id holds a `|` or a backtick.
* A `reduce` that stops halfway no longer leaves a short list that `repair` accepts.
* Logs, recordings, lists and reports are readable only by you.
* Reports and messages hide labelled passwords and tokens. This can hide harmless text too. Raw recordings still hold every value.

### Changed

* `reduce` removes the lists of an earlier run from the same `--out` folder. `repair` moves its earlier results to a `previous-*` folder.
* `--budgets` and `--budget` accept `50%` as well as `50`.
* `select` packs its logs as `*.tar.gz` files and counts parameter values as an extra column.
* Large recordings take less time and memory, and `repair` starts faster.

## 1.0.0

First public release of `lesstests`.

* Record a REST API suite through an HTTP proxy. A pytest plugin records when each test runs.
* Match requests to tests and pick a smaller suite from the traffic. Keep every observed coverage item or set a percentage of tests to keep.
* Run the pick with your own test runner. If a test fails on its own, try adding earlier tests back and check the result.
