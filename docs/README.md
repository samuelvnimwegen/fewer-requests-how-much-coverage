# lesstests

[Install the wheel and try four pytest tests](quick-start.md). The default pick
keeps recorded traffic items such as a route and its status. A smaller suite
can [miss a bug](../README.md#what-the-tool-does-not-see) even at 100%.
[Repair](commands.md#repair) checks whether the picked tests still run together.

Choose **once** for a single pick. For **every push**, set `LESSTESTS_SOURCES=1`
on the recording command first. See [daily plans and supported runners](daily.md).

## What do you use?

[Install the wheel in your project](quick-start.md#install-in-your-project).
Use a fresh private folder for each run. If you have an OpenAPI file, add
`--openapi openapi.json` to `auto` or `reduce`. The tool then guesses fewer routes.
For FastAPI, you can save `/openapi.json` from your app first.

Once the setup of your guide is done, [one `auto` command](commands.md#suite-wrappers)
can record, pick and check for most runners. The separate steps give you more control.

| What do you use? | First step | Guide |
|---|---|---|
| pytest against a local HTTP server | `lesstests auto --upstream 8000 --out run --repair -- python -m pytest tests` | [Client reads API_PORT or a URL](pytest.md#local-http-server) |
| FastAPI, Flask, Django or aiohttp with pytest | `lesstests auto --in-process --out run --repair -- python -m pytest tests` | [Every push](daily.md#direct-pytest-clients) or [one run](pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server) |
| Tornado default client and test server with pytest | `lesstests auto --in-process --out run --repair -- python -m pytest tests` | [Every push](daily.md#direct-pytest-clients) or [one run](pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server) |
| Jest with Supertest(app) | Set `JS` and `RUNNER` in the linked block, then use `node "$JS" jest --in-process run -- tests/app.test.js` | [One block through daily](javascript.md#jest-and-supertest-in-one-process) |
| Vitest, Mocha or node:test with Supertest and an app object | Use `auto --in-process` with your runner | [Vitest projects](javascript.md#vitest) or [other runners](javascript.md#a-server-in-the-test-process) |
| Direct Fetch handlers such as Hono | Wrap the handler with `LESSTESTS_FETCH` before recording in process | [Fetch handler setup](javascript.md#requests-sent-straight-to-a-handler) |
| Jest, Vitest, Mocha, node:test or Playwright | For a separate server, including Supertest with a URL, start `lesstests watch --listen 0 --upstream 8000 --out run --runner jest` with your runner | [JavaScript and TypeScript](javascript.md#choose-where-the-server-runs) |
| Spring MockMvc, WebTestClient or REST Assured | Cache jars with `mvn test` or `./gradlew test`, then `lesstests watch --runner junit --in-process --out run` | [Spring without a proxy](jvm.md#spring-boot-without-a-proxy) |
| Ktor `testApplication` with JUnit 5 | Cache jars with `./gradlew test`, then `lesstests watch --runner junit --in-process ktor --out run` | [Ktor without a proxy](jvm.md#ktor-without-a-proxy) |
| ScalaTest with sbt, with Akka HTTP or Pekko HTTP route tests | Cache jars with `sbt test`, then `lesstests watch --runner scalatest --in-process --out run` | [ScalaTest](jvm.md#scalatest-with-sbt) |
| JUnit or TestNG against a server | Cache jars, then `lesstests watch --runner junit --listen 0 --upstream 8000 --out run` | [Java and Kotlin](jvm.md) |
| Postman v2 collection | `npm install --save-dev newman@6` | [Record and export](postman.md) |
| PHPUnit with Laravel or Symfony | Register the listener before `python -m lesstests.suite.php --out run -- tests/Feature` | [PHP](php.md) |
| Pest with Laravel | Register the listener before `python -m lesstests.suite.php --pest --out run -- tests/Feature` | [Pest](php.md#pest-with-laravel) |
| Phoenix ConnTest with ExUnit | Add the hook to ConnCase, then run `python -m lesstests.suite.elixir --out run test/api_web` | [Phoenix](phoenix.md) |
| Rails with Minitest | `python -m lesstests.suite.ruby --out run test/integration/*_test.rb` | [Integration tests](rails.md#minitest) |
| Rails RSpec request specs through ActionDispatch | `python -m lesstests.suite.ruby --rspec --out run spec/requests/*_spec.rb` | [Request specs and limits](rails.md#rspec) |
| Sinatra, Grape or another Rack app with Rack::Test | `python -m lesstests.suite.ruby --rack --rspec --out run spec/api/*_spec.rb` | [Rack apps](rails.md#sinatra-grape-and-other-rack-apps) |
| ASP.NET Core with xUnit and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --install` | [xUnit](dotnet.md) |
| ASP.NET Core with NUnit and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --runner nunit --install` | [NUnit](dotnet.md#nunit-and-mstest) |
| ASP.NET Core with MSTest and WebApplicationFactory | `dotnet restore`, then `python -m lesstests.suite.dotnet --runner mstest --install` | [MSTest](dotnet.md#nunit-and-mstest) |
| Robot Framework with RequestsLibrary | `python -m lesstests.suite.robot --control 7702 -- tests` after watch | [Small demo suites](robot.md) |
| Go tests and handlers | `python -m lesstests.suite.go --install pets` with your package name | [Go](control.md#go-run-with-go-12612) |
| Rust integration tests | `lesstests watch --listen 7700 --upstream 7701 --out run --control 7702` | [Cargo targets](rust.md) |
| Rust axum tests with `oneshot` | `python -m lesstests.suite.rust --install src/lesstests.rs` | [The layer](rust.md#axum-without-a-port) |
| Rust Actix tests with `call_service` | `python -m lesstests.suite.rust --install src/lesstests.rs --actix` | [The layer](rust.md#actix-web-without-a-port) |
| Several APIs in one run | `lesstests watch --service login 7703 7701 --service shop 7704 7702 --out run` | [One proxy per API](any-suite.md#recording-several-apis-in-one-run) |
| pytest with containers on Linux | For an API in Docker Compose, set `API_PORT`, then `docker compose up -d --wait --no-build --pull never api` | [Containers](containers.md) |
| Fixed HTTP address | `lesstests watch --listen 7700 --upstream 7701 --out run` | [Proxy settings](fixed-address.md) |
| Changing HTTP ports on a trusted local machine | `lesstests watch --listen 7700 --upstream any-local --out run` | [Loopback proxy](fixed-address.md) |
| Behave scenarios and example rows | `python -m lesstests.suite.behave --control 7702 -- features` after watch | [Small demo suites](behave.md) |
| Hurl, Karate or a custom runner | `lesstests watch --listen 7700 --upstream 7701 --out run --control 7702` | [Hurl](hurl.md), [Karate](karate.md), [control port](control.md) |

## Where to read more

| Page | What it explains |
|---|---|
| [Upgrade from 1.0.0](upgrade.md) | Compare the picks, check the new list and make a daily plan |
| [How it works](how-it-works.md) | What every step does, and why it does it that way |
| [Java setup](setup.md) | What to install for each thesis subject |
| [Commands](commands.md) | Every command with its options |
| [Suites of any framework](any-suite.md) | The one file layout for a suite in any language, the items read from it, and `reduce` |
| [Output](output.md) | The files a run writes |
| [Boundary values](boundary.md) | Where the edges of a request value come from |
| [Contributor guide](contributors.md) | Code map and development checks |
