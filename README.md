# Fewer Requests, How Much Coverage?

[Try it with four tests](#try-it-with-four-tests) or [choose your runner](#what-do-you-use).

`lesstests` records HTTP requests from REST API tests and chooses a smaller set
of passing tests. It can run that set and restore tests it needs. It leaves
your tests in place. **A pick can keep 100% of recorded traffic items and still miss bugs.**
Two tests can get the same response and make different assertions. An item is one observed
fact, such as a status on a route or a field in a response.

Use the smaller list **once**, or make a plan for **every push** that also runs new tests.
If you are not sure, set `LESSTESTS_SOURCES=1` on the recording command. A plan needs it, and a
[supported daily runner](docs/daily.md). Keep a full run at night.

Already using 1.0.0? [Compare your old pick and upgrade](docs/upgrade.md).

## Try it with four tests

Use [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer on Linux or macOS.
Clone this repository and start at its root. This builds the wheel and copies
[the example](examples/test_counter.py) into a new temporary folder.
The original 1.0.0 release lacks `auto`. The example starts its own API on `COUNTER_PORT`.

```bash
demo=$(mktemp -d) &&
uv build --wheel --out-dir "$demo" &&
cp examples/test_counter.py "$demo/" &&
cd "$demo" &&
uv venv &&
. .venv/bin/activate &&
uv pip install ./lesstests-*.whl pytest &&
export COUNTER_PORT=$(python -c 'import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])') &&
LESSTESTS_SOURCES=1 lesstests auto --upstream "$COUNTER_PORT" --out run --repair --report -- python -m pytest -q test_counter.py &&
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json &&
python -m pytest -q test_counter.py -p lesstests.suite.plugin --lesstests-daily daily.json
```

Four tests make five requests. The pick keeps two tests. One needs an earlier
increment, so repair restores it. The daily run should pass three tests and
leave one out. Keep the run folder private. URLs and bodies can contain secrets.

The smaller list is in `run/checked/repaired.txt`. With pytest 8.2 or newer you run it with
`python -m pytest @run/checked/repaired.txt`. [Other runners](docs/commands.md#run-the-finished-list) have their own command.
The [quick start](docs/quick-start.md) explains this example step by step.

## What do you use?

[Install the wheel in your project](docs/quick-start.md#install-in-your-project).
Use a fresh private folder for each run. If you have an OpenAPI file, add
`--openapi openapi.json` to `auto` or `reduce`. The tool then guesses fewer routes.
For FastAPI, you can save `/openapi.json` from your app first.

Once the setup of your guide is done, [one `auto` command](docs/commands.md#suite-wrappers)
can record, pick and check for most runners. The separate steps give you more control.

| What do you use? | First step | Guide |
|---|---|---|
| pytest against a local HTTP server | `lesstests auto --upstream 8000 --out run --repair -- python -m pytest tests` | [Client reads API_PORT or a URL](docs/pytest.md#local-http-server) |
| FastAPI, Flask, Django or aiohttp with pytest | `lesstests auto --in-process --out run --repair -- python -m pytest tests` | [Every push](docs/daily.md#direct-pytest-clients) or [one run](docs/pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server) |
| Tornado default client and test server with pytest | `lesstests auto --in-process --out run --repair -- python -m pytest tests` | [Every push](docs/daily.md#direct-pytest-clients) or [one run](docs/pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server) |
| Jest with Supertest(app) | Set `JS` and `RUNNER` in the linked block, then use `node "$JS" jest --in-process run -- tests/app.test.js` | [One block through daily](docs/javascript.md#jest-and-supertest-in-one-process) |
| Vitest, Mocha or node:test with Supertest and an app object | Use `auto --in-process` with your runner | [Vitest projects](docs/javascript.md#vitest) or [other runners](docs/javascript.md#a-server-in-the-test-process) |
| Direct Fetch handlers such as Hono | Wrap the handler with `LESSTESTS_FETCH` before recording in process | [Fetch handler setup](docs/javascript.md#requests-sent-straight-to-a-handler) |
| Jest, Vitest, Mocha, node:test or Playwright | For a separate server, including Supertest with a URL, start `lesstests watch --listen 0 --upstream 8000 --out run --runner jest` with your runner | [JavaScript and TypeScript](docs/javascript.md#choose-where-the-server-runs) |
| Spring MockMvc, WebTestClient or REST Assured | Cache jars with `mvn test` or `./gradlew test`, then `lesstests watch --runner junit --in-process --out run` | [Spring without a proxy](docs/jvm.md#spring-boot-without-a-proxy) |
| Ktor `testApplication` with JUnit 5 | Cache jars with `./gradlew test`, then `lesstests watch --runner junit --in-process ktor --out run` | [Ktor without a proxy](docs/jvm.md#ktor-without-a-proxy) |
| ScalaTest with sbt, with Akka HTTP or Pekko HTTP route tests | Cache jars with `sbt test`, then `lesstests watch --runner scalatest --in-process --out run` | [ScalaTest](docs/jvm.md#scalatest-with-sbt) |
| JUnit or TestNG against a server | Cache jars, then `lesstests watch --runner junit --listen 0 --upstream 8000 --out run` | [Java and Kotlin](docs/jvm.md) |
| Postman v2 collection | `npm install --save-dev newman@6` | [Record and export](docs/postman.md) |
| PHPUnit with Laravel or Symfony | Register the listener before `python -m lesstests.suite.php --out run -- tests/Feature` | [PHP](docs/php.md) |
| Pest with Laravel | Register the listener before `python -m lesstests.suite.php --pest --out run -- tests/Feature` | [Pest](docs/php.md#pest-with-laravel) |
| Phoenix ConnTest with ExUnit | Add the hook to ConnCase, then run `python -m lesstests.suite.elixir --out run test/api_web` | [Phoenix](docs/phoenix.md) |
| Rails with Minitest | `python -m lesstests.suite.ruby --out run test/integration/*_test.rb` | [Integration tests](docs/rails.md#minitest) |
| Rails RSpec request specs through ActionDispatch | `python -m lesstests.suite.ruby --rspec --out run spec/requests/*_spec.rb` | [Request specs and limits](docs/rails.md#rspec) |
| Sinatra, Grape or another Rack app with Rack::Test | `python -m lesstests.suite.ruby --rack --rspec --out run spec/api/*_spec.rb` | [Rack apps](docs/rails.md#sinatra-grape-and-other-rack-apps) |
| ASP.NET Core with xUnit and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --install` | [xUnit](docs/dotnet.md) |
| ASP.NET Core with NUnit and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --runner nunit --install` | [NUnit](docs/dotnet.md#nunit-and-mstest) |
| ASP.NET Core with MSTest and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --runner mstest --install` | [MSTest](docs/dotnet.md#nunit-and-mstest) |
| Robot Framework with RequestsLibrary | `python -m lesstests.suite.robot --control 7702 -- tests` after watch | [Small demo suites](docs/robot.md) |
| Go tests and handlers | `python -m lesstests.suite.go --install pets` with your package name | [Go](docs/control.md#go-run-with-go-12612) |
| Rust integration tests | `lesstests watch --listen 7700 --upstream 7701 --out run --control 7702` | [Cargo targets](docs/rust.md) |
| Rust axum tests with `oneshot` | `python -m lesstests.suite.rust --install src/lesstests.rs` | [The layer](docs/rust.md#axum-without-a-port) |
| Rust Actix tests with `call_service` | `python -m lesstests.suite.rust --install src/lesstests.rs --actix` | [The layer](docs/rust.md#actix-web-without-a-port) |
| Several APIs in one run | `lesstests watch --service login 7703 7701 --service shop 7704 7702 --out run` | [One proxy per API](docs/any-suite.md#recording-several-apis-in-one-run) |
| pytest with containers on Linux | For an API in Docker Compose, set `API_PORT`, then `docker compose up -d --wait --no-build --pull never api` | [Containers](docs/containers.md) |
| Fixed HTTP address | `lesstests watch --listen 7700 --upstream 7701 --out run` | [Proxy settings](docs/fixed-address.md) |
| Changing HTTP ports on a trusted local machine | `lesstests watch --listen 7700 --upstream any-local --out run` | [Loopback proxy](docs/fixed-address.md) |
| Behave scenarios and example rows | `python -m lesstests.suite.behave --control 7702 -- features` after watch | [Small demo suites](docs/behave.md) |
| Hurl, Karate or a custom runner | `lesstests watch --listen 7700 --upstream 7701 --out run --control 7702` | [Hurl](docs/hurl.md), [Karate](docs/karate.md), [control port](docs/control.md) |

For [commands and output](docs/README.md), use the docs in this checkout.
[Release 1.0.0](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/releases/tag/lesstests-v1.0.0)
has its own [quick start](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/lesstests-v1.0.0/docs/quick-start.md).

## What the tool does not see

A pick can miss faults that the full suite finds, including faults in response
headers. On some projects in our tests, random lists of the same size found more
planted faults on average than the pick. Run the full suite now and then,
for example every night or before a release.

The default pick, `cover`, is the shortest list that keeps every item. If you ask
for a percentage below its size, the pick leaves items out. There is no proof that such a short list finds more faults
than a random list of the same size. Use `cover` if you can.

## Thesis

I keep every version of the scope description for my master's thesis here. I'm doing the thesis at the University of Antwerp in the LORE research group. My promotor is Prof. Serge Demeyer and my daily supervisor is Tolgahan Bardakci.

## Versions

Newest first.

| Version | Date | Status | PDF |
|---|---|---|---|
| 1.3 | 22 November 2026 | Will be sent to Prof. Demeyer | [Scope v1.3](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/main/versions/v1.3/Scope_Samuel_van_Nimwegen_v1.3.pdf) |
| 1.2 | 12 November 2026 | Reviewed, replaced by 1.3 | [Scope v1.2](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/main/versions/v1.2/Scope_Samuel_van_Nimwegen_v1.2.pdf) |
| 1.1 | 20 October 2026 | Reviewed, replaced by 1.2 | [Scope v1.1](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/main/versions/v1.1/Scope_Samuel_van_Nimwegen_v1.1.pdf) |
| 1.0 | 29 September 2026 | Reviewed, replaced by 1.1 | [Scope v1.0](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/main/versions/v1.0/Scope_Samuel_van_Nimwegen_v1.0.pdf) |

## What changed in 1.3

I worked in the suggestions on scope 1.2. This is the version that will be sent to Prof. Demeyer.

* The text says "test suite reduction" instead of "test selection". The subtitle is now "Shared Setup and Test Suite Reduction for REST APIs", and the step of the tool is called Reduce.
* There are three research questions instead of five. One is about sharing setup, one about test suite reduction and one about boundary values.
* The break even runs moved to the question about sharing setup, next to requests, resets and run time.
* The Experiments have one paragraph per research question. Random, Greedy and FAST-R are the baselines for the reduced suites, and random valid values are the control for boundary values.
* "Assertions kept" is no longer a metric of its own. A test that loses an assertion in a shared run is counted under "Tests run alone".

## What changed in 1.2

I went through every comment in the second review.

* The title and subtitle are the ones from the review.
* Every research question asks one thing, and the text never makes a research question do something. There are five now, and boundary values got their own RQ4.
* The data grew. The study uses all five APIs of Besjes et al., and EvoMaster generates a suite for the three APIs that run locally. That makes 13 suites.
* Select can also build a regression suite and a smoke suite.
* Greedy and FAST-R join Random as test suite reduction baselines.
* Replay compares the answers a test gets with the answers it got when it ran alone. That's how the scope handles tests that depend on each other in a shared run.
* Table 1 has proper column titles and corrected test counts, and the metrics follow the five new research questions.

## What changed in 1.1

I rewrote the scope after the first review and went through every comment in the annotated PDF.

* I took out everything that read like a status report. The document now only defines the study.
* Every section now matches its title. The problem statement covers the problem, why it matters, the gap and the value of solving it. Method walks through the five steps of the tool in order, and Evaluation starts with the data before any measuring.
* The data changed. The study now uses the test suites of Besjes et al. for Spotify, Google Drive and PetStore, from the reproduction package of the LORE group.
* I measure less. Black box coverage is the only measure, and every metric says what it counts and which research question it answers.
* The text says "we" instead of "I", "assertion" instead of "check", and uses concrete words instead of vague ones.
* The title has a more concrete subtitle, and a footnote lists four alternative titles for discussion.

## Data and replication

Use the Python environment in the [replication guide](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/blob/main/replication/README.md) to count the local suites.

```bash
python replication/scripts/audit.py scope
```
