# Commands

For an installed wheel, run `lesstests` directly. The examples below use `uv run` from a source checkout. Start with the [quick start](quick-start.md) for a pytest suite.

## A full run

Follow the [Java setup](setup.md#what-to-install) first. PetStore needs the
[local Docker image](setup.md#petstore) and the Maven test project
from the reproduction package of Besjes et al. Point `--project` at
`projects/petstore` in that package. Look for `pom.xml`,
`specification-petstore.json` and `src/test/java/generations/single_agent/`.
Keep the output outside that folder. For concurrent runs, choose a free
[lane](setup.md#parallel-runs) with `LESSTESTS_LANE` and a separate output folder.

Set the path to the RESTCov script in the shell that runs these commands.

```bash
export LESSTESTS_RESTCOV=/path/to/RESTCov/restcov.py
```

PetStore, with Merge:

```bash
uv run lesstests record --project /path/to/petstore --suite single-agent --out runs/petstore-single
uv run lesstests coverage --recording runs/petstore-single
uv run lesstests select --recording runs/petstore-single
uv run lesstests merge --recording runs/petstore-single --out runs/petstore-single-merge
uv run lesstests bench --merge runs/petstore-single-merge --rounds 10
```

For a first check, use `--rounds 1`. Bench still runs its Original warmup.
To benchmark without rewriting any tests, replace the last two commands with
the following pair.

```bash
uv run lesstests plan --recording runs/petstore-single --out runs/petstore-single-plan
uv run lesstests bench --plan runs/petstore-single-plan --rounds 1
```

VAmPI and Restful Booker work the same way as PetStore for `record`, `coverage` and `select`. Use `--subject vampi` with the `vampi-ACM` project or `--subject restful-booker` with the `restfulBooker` project. `merge` runs on them but finds nothing to merge, since it only joins tests that send one request, and every VAmPI test also sends `/createdb`.

A suite that EvoMaster generated for one of these three APIs runs as the suite `evomaster`, from a small Maven project of its own:

```bash
uv run lesstests record --subject vampi --project /path/to/vampi-evomaster --suite evomaster --out runs/vampi-evomaster
```

Fineract, with Plan in place of Merge:

```bash
JAVA_HOME=/path/to/jdk-25 uv run lesstests record --subject fineract --project /path/to/fineract --suite integration-tests --out runs/fineract
uv run lesstests plan --recording runs/fineract --out runs/fineract-plan
uv run lesstests bench --plan runs/fineract-plan --rounds 3
```

## record

| Option | What it does |
|---|---|
| `--subject` | `petstore` (the default), `vampi`, `restful-booker`, `google-drive` or `fineract` |
| `--suite` | `single-agent` or `multi-agent`, `evomaster` for PetStore, VAmPI and Restful Booker, or `integration-tests` for Fineract |
| `--only` | Records only the tests whose id matches a regular expression, which is handy for a first try on a few classes. A later run without `--only` on the same folder records the rest. |
| `--compact-testng` | Zip the TestNG report of each passing test |
| `--code-coverage` | Runs the server with the JaCoCo agent |
| `--jacoco` | Folder with `jacocoagent.jar` and `jacococli.jar`. You can also set `LESSTESTS_JACOCO` |
| `--app-memory-mib` | Caps the application container in MiB, with no extra swap allowance |
| `--database-memory-mib` | Caps the separate Postgres container in MiB, with no extra swap allowance |
| `--test-heap-mib` | Sets the maximum heap of each test JVM in MiB, including JUnit discovery |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

* All three limits are optional and off by default. Record saves them under `memory_limits` in `meta.json`. To add, change or remove a limit, use a new recording folder. Other commands keep their own settings.
* Leave room for native memory outside the test heap. The flags do not limit the build or the JaCoCo helper. A conflicting JVM heap setting in the project or environment stops the run. The Fineract server already asks for a 2 GiB heap, so its container needs more than that.
* If the test JVM times out or leaves no test verdict, `record` tries once more under the same reset policy. A second missing verdict saves the test as `error` with its reason. Record lists those tests at the end and retries them on resume. Three consecutive tests without a verdict after both attempts stop the run. Check the JVM output in `testng/` before resuming.
* Select, FAST++, Merge, Plan and Bench leave out tests with no verdict and their traffic. `coverage` reports the coverage with and without them. A failed assertion and a skip both count as verdicts. Resume a recording that stopped partway before measuring it.
* Limits can change garbage collection, timing and test outcomes. Each limited container gets a Docker check after each attempt. A failed check or a test JVM that exits on a heap error stops the run before the attempt is saved as a test result.
* `record` picks up where it stopped when it runs again on the same folder. It stops if the subject, suite, project, spec or image differ from the first run, or if a recorded test left the suite.
* The project is copied without its `target/` and `.git` folders, or `build/`, `.gradle/` and `.git` for Gradle, so `--out` must be outside it.
* For Maven, point `--project` at a project that builds its own tests. If the root only builds child modules, choose a module that builds on its own and contains the suite. A module that needs sibling projects at build time needs a standalone build first.
* TestNG tests need `@Test` on each test method. The full name `@org.testng.annotations.Test` works too. A class level annotation stops the run. Move it and its settings to the test methods and leave helpers unannotated.
* The single agent suites of VAmPI and Restful Booker do not compile as they were shipped. The copy gets two mechanical fixes. VAmPI files get the `java.util.Map` and `java.util.HashMap` imports they lack, and the Restful Booker classes take the names of their files, so `AuthTest` in `Auth.java` becomes `Auth`. The project itself stays as it is.
* The `evomaster` suite is JUnit 5 under Maven. Its project holds the generated classes in the package `evomaster.petstore`, `evomaster.vampi` or `evomaster.restfulbooker`, the API description under the name the subject expects (`specification-petstore.json` or `specification.json`), and a `pom.xml` with `junit-platform-launcher` as a test dependency. The tests must call the port the proxy takes, so set `baseUrlOfSut` in each class to it. Use lane zero because the tests cannot use the TestNG proxy listener. Merge and `fault-run` do not work on this suite.
* A recording made with `--code-coverage` and one made without it never resume into each other. `coverage`, `select`, `merge`, `plan` and `bench` count code coverage whenever the recording has it.

## coverage

```bash
uv run lesstests coverage --recording runs/petstore-single
```

This reads the saved request logs and the API description named in the recording.
Use `--restcov /path/to/RESTCov/restcov.py` if `LESSTESTS_RESTCOV` is unset.
The command prints two columns, with the tests, the requests and the items per criterion:

| Column | What it counts |
|---|---|
| `observed` | All saved traffic of a finished recording, also of tests without a verdict |
| `eligible` | Only tests with a verdict. A failed assertion and a skip count as verdicts. |

Every other command, such as `select` and `bench`, uses the eligible coverage. The two columns are equal when every test has a verdict, and then nothing is measured twice. An item that several tests reach counts once.

* `coverage/coverage-comparison.json` holds both columns, the tests without a verdict and the items that only those tests reached. Only the owner can read it.
* `coverage/coverage.json` holds the seven RESTCov criteria of the eligible tests. `coverage/parameter-values.json` holds their [parameter values](#parameter-values-the-eighth-criterion). Without an API description the parameter values are left out of both columns.
* With code coverage, both columns also get the JaCoCo counts of the server classes. These include what the server covers while it starts. If a test without a verdict has no dump, only the eligible count is given.
* Only the last attempt of a test is saved, so the traffic of an earlier attempt is in neither column.
* A recording that stopped early is refused. Resume it with `record` and run `coverage` again. Earlier results move to a `previous-` folder inside `coverage/`.

## rerun

Runs the tests of a recording again, each alone in its own JVM through the proxy, as `record` does, but in a chosen order and with a chosen reset policy. It runs from the recording's compiled copy of the project, so nothing compiles again.

```bash
uv run lesstests rerun --recording runs/petstore-single --out runs/single-writes --policy after-writes --seed 1
```

| Option | What it does |
|---|---|
| `--recording` | The recording to run from |
| `--out` | A new folder for the run. A folder that already holds a run is refused, since a run can't pick up where it stopped. |
| `--policy` | When the service is reset, see the table below. The default is `every-test`. |
| `--order` | A file with one test id per line. Without it, every recorded test runs, sorted by id, which is the order `record` runs a TestNG suite in. A recording doesn't store its order, so for a JUnit suite such as Fineract this is not the order `record` used. |
| `--seed` | Shuffles the order with this seed |
| `--write` | A request that changes the data although its method is GET, HEAD or OPTIONS, named as `'GET /reset'`. The path is matched exactly and the query is left out. `after-writes` and `after-unsafe` count it as a request with another method. It may repeat. Without it nothing changes. |
| `--env-file` | A file of `NAME=value` lines the tests read |

| Policy | The service is reset before a test when |
|---|---|
| `every-test` | Always. This is what `record` does on PetStore. |
| `every-class` | The test is of another class than the test before it. In a shuffled order a class can come back and then gets another reset. |
| `after-writes` | Since the last reset, a request with a method other than GET, HEAD or OPTIONS got a status under 400 |
| `after-unsafe` | Since the last reset, any request with a method other than GET, HEAD or OPTIONS was sent, whatever its status |
| `once` | The test is the first of the run |
| `after-difference` | The test is the first of the run. After that, a test whose outcome differs from its outcome in the recording gets a reset and runs again, and its second run is kept. This follows Haftmann, Kossmann and Kreutz (CIDR 2005). |

Every policy resets before the first test. For `after-writes` and `after-unsafe`, a request that got no full answer from the service also counts, since it may have reached the service. Only PetStore has been run this way so far.

## compare

Compares two runs of the same tests, such as two `rerun` folders, test by test.

```bash
uv run lesstests compare --base runs/petstore-single --other runs/single-writes --out compare.json
```

That uses the recording and the [rerun above](#rerun). The seed shuffles
the order and the reset policy changes too. To keep the order the same and measure
which fields change even under the same policy, run the reference policy twice
with the same seed. Each rerun needs a fresh folder. A missing or empty
input makes `compare` stop with `No records in` and the folder names.

```bash
uv run lesstests rerun --recording runs/petstore-single --out runs/single-every --policy every-test --seed 1
uv run lesstests rerun --recording runs/petstore-single --out runs/single-every-2 --policy every-test --seed 1
uv run lesstests compare --base runs/single-every --other runs/single-writes --noise runs/single-every runs/single-every-2 --out compare-noise.json
```

A test differs when its outcome differs, when its list of method, path and status differs, or when a field of an answer body differs. The query pairs of a path are sorted first, since a client may send them in any order. `--noise` takes two runs of the base policy in the same order. The body fields that differ between those two, such as a server time, are left out for that test, in the same answer of the test and in every item of a list. A field that is noisy in the first answer still counts in the second. A test whose outcome or calls differ between the two noise runs is listed as unstable.

A test whose only differences sit in the bodies of answers with a 5xx status, such as a stack trace, is listed apart under `Only the body of a server error differs:`. It counts under `error_bodies` and not under `differ` or `fields`. A test whose status differs is never in this group, since its calls differ. `compare` exits with 0 whatever differs, as it did before, so a run where only error bodies differ also exits with 0.

## auto

See [REST test tools](rest-tools.md) for Tavern, Schemathesis, Hypothesis, pytest-bdd,
PactumJS, Frisby and the control port recipes.

Run an API suite once, record the traffic and pick tests. Add `--repair` to
run the pick and check it. See the [quick start](quick-start.md).
Choose **one** example and use a fresh output folder.

For pytest against a server, have the tests read the API address from `BASE_URL`.

```bash
lesstests auto --upstream 8000 --url-env BASE_URL --out run --repair -- python -m pytest tests
```

For a pytest client that calls the app directly, use the same test command without a proxy.

```bash
lesstests auto --in-process --out run --repair -- python -m pytest tests
```

For Mocha with a server in the test process, give the test file.

```bash
lesstests auto --in-process --out run --repair -- npx mocha test/api.js
```

For Node's own test runner, list each test file explicitly.

```bash
lesstests auto --in-process --out run --repair -- node --test test/api.test.js
```

For JUnit with a Spring client in the test process, cache the jars with `mvn test` first.

```bash
lesstests auto --in-process --out run --runner junit --repair -- mvn test
```

Use `--in-process` instead of proxy options for [pytest clients](any-suite.md),
[Node servers](javascript.md#a-server-in-the-test-process) with Jest, Vitest, Mocha or explicit node:test files,
[Spring](jvm.md#spring-boot-without-a-proxy) with JUnit or TestNG on Maven or Gradle,
and [Ktor](jvm.md#ktor-without-a-proxy) when a build file names `ktor-server-test-host` and no Spring library.
Only the original run records HTTP calls. Playwright needs a proxy.

| Option | What it does |
|---|---|
| `--upstream` | HTTP API port or host:port |
| `--listen` | Proxy port or host:port, by default a free port on 127.0.0.1 |
| `--port-env` | Variable the suite reads for the port, by default `API_PORT` |
| `--url-env` | Instead set this variable to the base URL, such as `http://127.0.0.1:8001` |
| `--out` | A new folder for the files of `watch` and `join`, with `pick/` for `reduce` and `checked/` for `repair` |
| `--budget` | `cover` by default, or a percentage such as `50` |
| `--report` | Explain the pick before repair in [Markdown and HTML](any-suite.md#reading-the-report) under `pick/` |
| `--before` | Shell command to reset the API before the original suite and each repair run |
| `--runner` | Choose a [suite wrapper](#suite-wrappers) or override detection with `pytest`, `node`, `jest`, `vitest`, `mocha`, `playwright`, `junit`, `testng`, `maven` or `gradle` |
| `--classpath` | Jars for compiling a JVM listener if the Maven or Gradle cache lacks them |
| `--repair` | Check the pick with the same runner, or supply a [repair command](#repair) |
| `--scope` | Use this [repair scope](#repair) in place of the automatic file or class preference. Requires `--repair`. |

Put the suite command after `--` and run tests in sequence from the project root.
With a proxy, the original suite gets the proxy address. Repair and resets get the real API address.
If the API keeps state, add `--before ./reset-api` to reset it before every run.

| Suite | Example after `--` |
|---|---|
| pytest | `python -m pytest tests` |
| Jest | `npx jest tests/api` |
| Vitest | `npx vitest run tests/api` |
| Mocha | `npx mocha test/api.js` |
| Playwright Test | `npx playwright test api.spec.ts` |
| Maven | `./mvnw test` or `mvn test` |
| Gradle | `./gradlew test` or `gradle test` |

For pytest the command gets the standalone marks plugin through `PYTHONPATH` and
`PYTEST_ADDOPTS`. Default repair keeps the launcher and drops the original options
and test paths. It keeps pytest-randomly from changing the order. For a custom launcher use `--runner pytest` and give the repair
command, for example `--repair 'python -m pytest -p no:randomly {tests} --junitxml={report}'`.

If the first default pytest check gives no usable report, look for a setup option
the check lost. For example, move `-m http_api` from the pytest command to
`PYTEST_ADDOPTS='-m http_api'` before `lesstests auto` if the project skips API tests by default.
Keep plugins that are only for recording on the original command. Pytest code 4 means
a usage error. Code 5 means no tests were collected or selected.

For [Node suites](javascript.md), install the
runner locally. Give the runner name directly or through `npx`, `npm exec --`,
`pnpm exec` or `yarn`. The Node helper runs the local package with the same
filters for recording and repair. Give the underlying command for a package script.

For [Java and Kotlin](jvm.md), run the tests
normally once to cache the jars. The tool looks for JUnit or TestNG dependencies
in the root POM, or `useJUnitPlatform` or `useTestNG` in the Gradle build file.
Choose the listener explicitly if the build uses a parent or a separate module.

```bash
lesstests auto --upstream 8000 --out run --runner junit --before ./reset-api --repair --report -- mvn test
```

Use one framework per run and keep class and method names unique across Maven
modules. Use one Gradle test task. Keep the output outside folders the build cleans.
Repair reads fresh method results from the listener and requires exactly the selected
methods. The build still decides their order.

When tests fail, the command still picks from passing tests with requests and
runs any requested repair. It returns 1 even if the launcher hid the failure or
the repaired list passes. Mocha can return a count of failures. The tool treats
that as 1 when the recording shows failures. A runner error without a recorded
failure stops the run without a pick. No requests in passing tests or a final
list that fails a check also gives 1. The [suite wrappers](#suite-wrappers) below
stop without a pick when a test fails or the runner reports an error.

Ctrl+C interrupts the runner and allows up to ten seconds for cleanup before
sending SIGTERM. After two more seconds it kills any remaining processes in
the group. A second Ctrl+C skips the wait. The command exits with 130.
SIGTERM, for example from `timeout` or a cancelled CI job, and a closed terminal
do the same, but a second one does not skip the wait.
Use a new folder to try again.

### Suite wrappers

Set up the hooks in the project first. Give the wrapper name to `--runner`
and put its test options and paths after `--`. Choose a new output folder each time.
These five wrappers record in process without a proxy.

| Setup | Example |
|---|---|
| [PHPUnit or Pest](php.md) | `lesstests auto --runner php --out run --repair -- tests/Feature` |
| [Rails](rails.md) | `lesstests auto --runner rails --out run --repair -- test/integration/*_test.rb` |
| [Go handlers](control.md#go-handlers-without-a-network-server) | `lesstests auto --runner go --out run --repair -- --run '^TestPets'` |
| [ASP.NET Core](dotnet.md) | `lesstests auto --runner dotnet --out run --repair -- --runner nunit --filter Pets` |
| [Phoenix](phoenix.md) | `lesstests auto --runner phoenix --out run --repair -- test/api_web` |

For Pest, put `--pest` before the PHP paths. For RSpec, use `--rspec spec/requests/*_spec.rb`
after `--`. Add `--rack` for [Sinatra, Grape and other Rack apps](rails.md#sinatra-grape-and-other-rack-apps).
Go's `--run`, the .NET filter and Phoenix paths apply only to recording.
Repair uses the exact ids in the pick.

For [Rust](rust.md), [Robot Framework](robot.md) and [Behave](behave.md), start the API first.
The tests must read the address from the variable you name. For Robot, `auto`
also sets the Robot variable of the same name.

```sh
lesstests auto --runner rust --upstream 7701 --url-env API --out run --repair -- --test api
lesstests auto --runner robot --upstream 7701 --url-env API_URL --out run --repair -- tests
lesstests auto --runner behave --upstream 7701 --url-env API_URL --out run --repair -- features
```

All eight wrappers stop on a nonzero recording exit code and return it without a pick.
On success, `auto` joins the files when needed, writes the pick under `run/pick`
and uses the same wrapper for each requested check under `run/checked`.

## watch and join

When you run `watch` or `join` again, it moves the old `suite.jsonl` into a `previous-*` folder.
Only a complete new recording appears at the original path.

`watch` records calls through the proxy. `join` matches them to test times and [counts calls outside tests separately](any-suite.md#the-layout).
See [My tests have a fixed address](fixed-address.md) if you cannot change the URL in the tests.

```bash
uv run lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out runs/meili
```

Leave `watch` running. In another terminal, point the tests at port 7700 and
run the [suite with marks](pytest.md#when-the-client-uses-a-network-port). After the suite finishes,
stop `watch` with Ctrl+C in the first terminal. Then join the logs.

```bash
uv run lesstests join --run runs/meili
```

For [parallel recording](any-suite.md#parallel-recording), add `--workers 4` to `watch` and set `--url-env` to the variable the suite reads for its base URL (default `API_URL`). This works with pytest-xdist, Jest and Vitest.

## postman

[Record and check a Postman collection](postman.md) with Newman, then export a smaller collection.

```bash
lesstests postman --collection pets.json --out run
```

## select

Repeating `select` moves the previous selection, report and measured logs into a `previous-*` folder.
Only the new budgets appear in the current selection folder.

`select` reuses the saved coverage until the recording changes.
Repeating `coverage` moves the previous measurements and parameter counts into a `previous-*` folder.
The recording and server coverage dumps stay in place.

For `--budgets`, both `60` and `60%` mean 60 percent. A budget of `0.6` means
0.6 percent. The tool prints a reminder for percentages below 1.

| Option | What it does |
|---|---|
| `--budgets` | The percentages of the suite to keep (default `75 50 25`), or `cover` for the smallest size that covers every RESTCov item the pool can reach |
| `--traffic` | With `--budgets`, the traffic families that count as items next to RESTCov, such as `disagreements`, see below |
| `--baselines` | The suites Selected is compared with: `random`, `length-matched-random`, `greedy`, `fast++` and `tied` (default `random length-matched-random`), see below |
| `--draws` | How many suites per budget each baseline with a seed draws (default 30) |
| `--seed` | The seed of the draws |
| `--passing-only` | Limits every pick to tests that passed alone |
| `--filling-rule` | How the places a cover leaves free get filled (default `fewest-requests`), see below |
| `--objective tests` | Picks the fewest tests that keep every item, see below |
| `--parameter-values` | Selected also keeps the parameter value items, the eighth criterion, see below. Off by default, so the picks stay the same. Not with `--objective`. |

For the default budget study, look in `selection/report.md` for the comparison
and `selection/selection.json` for the test IDs in each version. Both files
are inside the recording folder.

### Parameter values, the eighth criterion

RESTCov counts seven criteria. The eighth one, parameter value coverage after Martin-Lopez, Segura and Ruiz-Cortes (A-TEST 2019), is counted by the tool. Only a parameter with a closed set of values counts: an `enum`, or a `boolean` with the values `true` and `false`. One item is one documented value of one parameter of one operation that a request sends, like `GET /pet/findByStatus query:status=sold`.

* Query, header, path and form parameters count, and so do the fields of a JSON request body. A body field is named by its path, like `status`, `category.name` or `tags[].name`.
* Every local `$ref` is followed, and so are `allOf`, `oneOf` and `anyOf`, in a parameter schema and in a body. A `const` counts as a set of one value, and a type list that holds `boolean` as a boolean.
* A parameter that shows up twice, such as one body under two JSON media types, counts its values once.
* A list counts each of its values. A query or header list sent as one text is split the way the description says (`collectionFormat`, or `style` and `explode`).
* In the query, header, path and form a value is text and must spell the documented value. A boolean ignores case there, an enum text does not. In a JSON body the type must match too, so the string `"true"` is not the boolean `true`.
* A path value is read from the template, also when one segment holds several names, like `/files/{name}.{ext}`. A path the counter cannot split gives no item and a note.
* A value outside the documented set gives no item. A multipart body, cookies and a parameter with `content` in place of `schema` are not read. A list or a nested field in a form body is named like a JSON field (`tags[]`), so plain form keys do not reach it.

`coverage` saves these items in their own file, `coverage/parameter-values.json`, with the sha256 of the API description. `coverage.json` keeps RESTCov's seven criteria, so every version of the tool can still read it. Only `coverage` writes the new file. `select` reads it while it still fits the recording, the description and the reader, and otherwise counts the items in memory and writes nothing. `plan`, `merge` and `select --objective` never read them. The items need the API description the recording names. When it is missing, nothing is counted and `--parameter-values` stops with a message.

`select` always reports the parameter values each version loses when they were counted, and its column "All" then counts them too. Only `--parameter-values` puts them in the integer program, each worth one, like a RESTCov item.

### Baselines

Every baseline keeps as many tests as Selected at the same budget and picks from the same pool. A plain `select` runs the two random baselines. Greedy, FAST++ and the tied picks come in by name. This command gives the comparison of the scope, Selected against Random, Greedy and FAST++:

```bash
uv run lesstests select --recording runs/petstore-single --baselines random greedy fast++
```

RESTCov measures every suite once more, so the cost grows with the suites. At the default of 30 draws a plain `select` measures 61 suites per budget, this command 62, and all five baselines together 122.

| Baseline | How it picks | Picks per budget |
|---|---|---|
| `random` | Every suite of that size has the same chance. | One per draw |
| `length-matched-random` | Random, with as many tests at each exact request count as Selected. | One per draw |
| `greedy` | It keeps adding the test that reaches the most RESTCov items not reached yet. A tie goes to the test with the fewest requests, then to the lower test ID. When no test adds an item and places are left, it forgets the reached items and goes on over the tests not yet taken. | One |
| `fast++` | FAST++ of Cruciani et al. (ICSE 2019). It reads the text of the tests and no coverage. The first test is random. Each next test is drawn with a chance in proportion to its squared distance to the nearest test already taken. | One per draw |
| `tied` | Another suite that is exactly as good as Selected: as many tests, as many items, as many requests. See [Tied picks](#tied-picks). | One per draw |

Greedy counts RESTCov items only. An item of another kind in the study, such as a traffic item, never steers it. The same holds for the regression and smoke suites below.

FAST++ counts the words of two or more letters in each test, in lower case, and scales every count vector to length 1. The text of a test is its `@Test` method in the project copy of the recording. If one method of the suite cannot be found, such as in a JUnit suite, every test gets the text of its recorded requests in its place: method, path with query, and body. The report says which text was read.

FAST++ here differs from the paper and from its public code in these points:

* The paper projects the vectors to fewer dimensions to make distances cheap on huge suites. The tool skips that step and uses the exact distances.
* The paper's text weighs a word by its count. The tool scales every vector to length 1, as the public code does.
* The public code measures every distance to the first test only. The tool measures the distance to the nearest test already taken, as the paper's algorithm says.
* The paper reads whole test classes for Java. The tool reads one method, so the method name and its annotation are words of the vector. Two tests with the same body and different names are close but not equal.
* Distances are not rounded. Proportional word counts give identical vectors. For very close vectors the tool subtracts their coordinates directly so a small difference is still counted. A test at distance zero from a taken test is never drawn while a different vector is left.
* Draw `n` of FAST++ gets the seed of draw `n` of Random. Python gives both the same first number, so every FAST++ suite starts from the first test that Random drew in the same draw. The first test is still uniform over the pool, so the FAST++ mean is not biased. But the two baselines are tied draw by draw and are not independent.

### Tied picks

Selected is the answer of an exact program: the most items at the budget, then the fewest requests. Often many suites share that answer, and the solver returns one of them. Which one is the solver's choice and not part of the method. On suites where many tests reach the same items, most of what Selected keeps can hang on that choice. The baseline `tied` shows it:

```bash
uv run lesstests select --recording runs/petstore-single --baselines random tied --draws 100
```

A pick is **tied** with Selected when three counts are equal: the number of tests, the number of items the tests reach together, and the number of requests they send. The items need not be the same ones. At a budget where Selected loses items, a tied pick can lose other items, as long as it loses as many. A pick that reaches more items than Selected is not tied. Such a pick can only exist when the solver of Selected stopped inside its default gap before it reached the most items.

The three counts are the program of the default filling rule `fewest-requests`. The other filling rules fill their free places by an aim of their own, such as second hits or new values, which a tied pick would not hold. So `select` refuses `tied` together with another `--filling-rule` and says why. `--budgets cover` works: a tied pick of the smallest cover is another smallest cover with as few requests.

How one draw is made:

1. Every test of the pool gets a random weight between 0 and 1 from the seed of the draw.
2. An integer program takes, among all tied picks, the one with the lowest total weight. The three equalities are constraints of that program. The solver has to prove the lowest weight up to its tolerance of 1e-6. Two tied picks whose weights are closer than that are equal to the solver. So the pick follows from the seed, the pool and the solver version, and it repeats with the solver that `uv.lock` pins.
3. The tool counts the tests, items and requests of the drawn pick once more, without the solver. If one of the three differs from Selected, `select` stops with an error that names the budget and the draw. No draw is skipped.

One draw may take 600 seconds. If the solver has not proven the lowest weight by then, `select` stops with an error that names the budget and the draw. A pick found in that time is tied but not proven the lightest, so it is not used.

**The draws are not spread evenly over the tied picks.** Every tied pick can be drawn, because each one is the lightest for some weights. But a pick that is the lightest for more of the possible weights comes out more often. Tests that can stand in for each other, with the same items and the same requests, do get the same chance. So read the rows as "what other exact answers look like", not as a fair sample of all of them. Selected itself can be drawn too.

In each budget table the row of the tied picks reads like a Random row: the mean over the draws with the lowest and highest draw. Its name also says how many of the draws are different suites, and how many are Selected itself when there are any, like `Tied picks (97 different in 100 draws, 2 equal to Selected)`. When Selected is the only tied pick, every draw is Selected and the row says so. Every draw loses the same number of items among those Selected counts and sends the same number of requests. The count includes any traffic families given with `--budgets`. With `--parameter-values`, Selected and the tied picks count parameter values too. The "All" column includes measured parameter values and excludes traffic, so it can differ between draws. The spread shows in the single criteria where items are lost, in the server code with JaCoCo, and in anything a later step measures on the saved picks. Each draw is saved in `selection.json` as a version `tied` with its tests.

The draws use the seeds of Random, one per budget and draw number, so adding the baseline or a budget changes no other suite of the study. Draw `n` of the tied picks and draw `n` of Random read the same random numbers from that seed, as FAST++ does. The first weights of a tied draw follow the numbers that chose the tests of the Random draw, so the two picks share slightly more tests than two independent picks would. The means of both baselines are not biased by this. But the two are linked draw by draw, so do not treat tied draw `n` and Random draw `n` as independent.

### Regression and smoke suites

The budget study also builds the two suites without a budget that the scope names, with the exact program of Selected. The regression suite is the fewest tests that keep every RESTCov item the pool reaches. The smoke suite is the fewest tests that keep every operation the pool reaches. The report gives their tests and requests, and the items each loses against the full suite. The exact regression suite has the same target as `--budgets cover` without `--parameter-values` or `--traffic`.

When `greedy` is one of the baselines, Greedy builds both suites too. It stops adding tests when the set is reached, so its suites can be larger than the exact ones.

With `--passing-only` the pool is the tests that passed alone, and both suites aim at what those tests reach, not at what the full suite reaches. An item that only a failed test reaches can then never be kept, so the report counts it as lost against the full suite. `--objective tests` works the other way: there the full recording defines the required items, and a cover can be infeasible.

### Filling a leftover budget

With `select --filling-rule most-new-values`, Select keeps the smallest cover and spends the remaining places on request fields, values and statuses the kept tests haven't shown. `most-different` looks for request and response patterns outside the span of the kept tests. `random-fill` samples the remaining tests with the study seed. The two traffic rules break tied scores by full test ID. `cover-twice` gives as many items as possible a second hit and breaks ties by fewer requests. If the cover exceeds the budget, Select keeps the most items possible within that budget. The default, `fewest-requests`, uses the original solver at every size.

### Keeping prerequisites

If one test needs state left by another, give `select` or `plan` a JSON file with the exact ids in the recording.

```json
{
  "requires": {"sample.StateTest.bRead": ["sample.StateTest.aSeed"]},
  "failed_alone": ["sample.StateTest.bRead"]
}
```

```bash
uv run lesstests select --recording runs/example --prerequisites needs.json --budgets 50 cover
uv run lesstests select --recording runs/example --prerequisites needs.json --objective tests
uv run lesstests plan --recording runs/example --prerequisites needs.json --out runs/plan
```

* List every direct prerequisite in `requires`. A test with no entry needs nothing. Unknown ids and cycles stop the command. Use `{}` for the map to count failures alone without adding requirements.
* A successful [repair](#repair) can suggest an entry. Check each test with and without the tests in its `added` list, starting from a fresh service each time. Translate runner ids to recording ids. A repair can rely on another test already in the pick. Its `red_alone` is for the whole pick.
* `failed_alone` lists every test that did not pass when run separately with a fresh service, including skips and errors. If the recording reset the service before each test, you may omit this list to use its outcomes. With shared state, including a reset per class, supply the list from a separate check. One JVM per test still allows a previous test to change the server. Neither failures nor a reset policy identify prerequisites.
* Prerequisites count towards the budget. The solver follows chains and counts a shared prerequisite once. For example, a budget of one test cannot pick the reader above. This option runs Selected only, including the regression and smoke picks in a budget study. It takes no comparison baselines, draws, seed or custom filling rule.
* The report counts kept tests that did not pass alone. That count does not exclude them. `select --passing-only` still filters by recorded outcome. It also removes tests that need an excluded test before sizing percentage budgets. A minimum cover of the full recording may then be impossible.
* The list controls membership only. Check the execution order and run the pick. TestNG groups methods by class and sorts ids, and the runner can impose its own order.

### Selecting the fewest tests

This keeps every RESTCov item and every observed command and mode. Among the suites with the fewest tests, Select picks one with the fewest requests.

```bash
uv run lesstests select --recording runs/fineract --objective tests --traffic commands,modes
uv run lesstests plan --recording runs/fineract --out runs/fineract-plan --objective tests --traffic commands,modes,fields,readbacks --traffic-share 0.95
```

Without `--traffic`, Select keeps RESTCov alone. With traffic enabled, the default share is 1. A share of 0.95 requires at least 95 percent of the distinct items across the enabled families together. Every RESTCov item is still required. The report gives the full and kept counts per family.

| Family | What one item means |
|---|---|
| `commands` | One operation sent one value of the `command` query parameter. |
| `modes` | One operation sent one value of a boolean or choice field. Only fields with two through twelve observed values count. Choice names end in type, method, strategy, strategyCode, rule, frequency, calculation or enabled. |
| `fields` | One operation sent a JSON leaf field. Array positions count as the same path. |
| `readbacks` | A successful POST returned an integer `resourceId`. A later successful GET of that resource returned the same top level scalar field with the same type and value in that test. |
| `disagreements` | A red test failed a check: the operation of its last request, the expected value and the found value. See below. |

`select --objective tests` writes the chosen tests under `groups.Select.tests` in `selection/selection.json`. Budgets, baselines, draws and seeds belong to the fixed budget study. With `--passing-only`, only passing tests may be picked. The full recording still defines the required RESTCov items, so a cover can be infeasible. A traffic item that no passing test shows is no target then, as in the budget study.

### Keeping one red test per disagreement

A red test says that the service and the test disagree. RESTCov sees only the traffic, so a red test that reaches the same items as a green one can go. With `--traffic disagreements`, Select reads the failed check of every red test from the report in the `testng/` folder of the recording, and keeps at least one test for each distinct item made from it. An item is coarser than a check, as the list below says.

```bash
uv run lesstests select --recording runs/petstore-single --traffic disagreements --budgets 75 50 25 cover
uv run lesstests select --recording runs/petstore-single --objective tests --traffic disagreements
```

The first command is the budget study with one more kind of item. At a percentage, Selected keeps the most RESTCov items and disagreements together. At `cover` it keeps all of them that the pool shows. Any family can be given this way. `--objective` and `--traffic-share` still belong to the minimum cover alone. The second command is that minimum cover.

How an item is made:

* The report is `testng-results.xml` from TestNG, or a `TEST-*.xml` file in the JUnit XML format.
* The expected and the found value come from the message, such as `expected [400] but found [404]`. Words in front of them are left out. A message with no such pair gives the exception and its message as the found value.
* A failed check that prints no values of its own, such as `assertTrue`, reads `expected [true] but found [false]`. So different checks on one operation can become one item. On the VAmPI multi agent suite six red tests on `POST /users/v1/login` share the item `true`, `false`, and three of them look for three different error texts in the answer.
* A timeout message names the test itself. That name is masked, so tests that time out on one operation share an item.
* The operation is that of the last request the test sent, since a failed check stops the test. A red test that sent no request has no item. A teardown that sends requests after the failure moves the item to the wrong operation.
* Ids and made up values are masked, so two tests that differ only in those share one item. A UUID, a date or time and a run of four or more digits get a fixed word. So does every value of four or more characters that the test sent in a path, a query or a JSON body. Three digits stay, so a status code keeps its meaning.

With `--passing-only` no red test can be picked, so no disagreement is kept, in the budget study and in the minimum cover.

## har

Import a browser or proxy HTTP archive with one page per REST API test.

```bash
lesstests har --har pets.har --out run
lesstests reduce --recording run/suite.jsonl --out pick
```

* Use an API capture where each page groups the requests of one test. Leave out unrelated sites and page assets. The [recording](any-suite.md) keeps the path and query without the host. Keep both files private because URLs and bodies can hold secrets.
* Each `log.pages` entry needs a unique `id` on one line. Each request in `log.entries` needs a `pageref` naming its page. The importer refuses missing or ambiguous groups. The pick lists use the page ids in page order.
* HAR contains no assertion results. A page counts as passed if all its requests have HTTP answers, including error statuses. Status 0, −1, null or an interim response such as 100 or 103 means no final answer and fails the page. The request keeps a null status. A 101 protocol switch ends the HTTP exchange. A page without requests is skipped.
* Export with content to keep body fields. The importer reads text and base64 and counts bodies known to be missing. It cannot recover omitted data. A pick describes traffic coverage only. The archive has no runner for `repair`.

## reduce

`reduce` picks from a recording of a suite in any framework. An API description is optional. Its options, input file and output are on [Suites of any framework](any-suite.md).

A request can fail before its method, target or whole answer is known. An example is a TLS tunnel, which the
proxy cannot read. `join` then counts it for the passing test that sent it, in `incomplete_requests` in the head
of `suite.jsonl`. Every pick keeps these tests, also when they have no other request. `looks` skips them.
Errors outside tests, in failed tests and in earlier attempts have no effect on the pick.
Older versions refuse a recording with this field and ask for an update.

A passing test in pytest or Node can open a WebSocket that [goes around the proxy](fixed-address.md). `join` counts it in
`unseen_websockets` in the same head. Every pick keeps the test, and older versions refuse the file in the same way.

A retried JUnit test can leave open [which data row sent a request](jvm.md#retries). `join` counts those requests in
`mixed_rows`, with the same effect.

```bash
uv run lesstests reduce --recording runs/meili/suite.jsonl --out runs/meili/reduced
```

## why

`lesstests why test_login --recording run/suite.jsonl --pick pick` shows calls, shared items and losses.
After `auto` the folder is `--pick run/pick`.
Give a full test id or a unique part. For JavaScript tests, part of the readable title works too.
A folder uses `cover.txt` or the sole percentage list.
Use `--pick pick/50.txt` to choose a percentage.
Keep the original recording. For a single recording, `why` compares its SHA256 hash with the one in
`reduction.json`. Even a change to line endings matters. Older picks without a hash still work with a warning.
Repeat any `--looks`, `--openapi` and `--base-path` options from `reduce`. Only here means unique in this pick.
Matching items do not guarantee that the tests check the same things.

## daily

[Save covered tests to leave out on each push](daily.md) with
`lesstests daily --run run --kept run/checked/repaired.txt --out daily.json`.
Record with `LESSTESTS_SOURCES=1` first.
Use [`lesstests daily --check daily.json`](daily.md#check-whether-to-record-again)
to check a saved plan offline. Add [`--rotate 7`](daily.md#run-left-out-tests-in-turns) to run
each left out test on one of every 7 workdays.

## daily-jvm

[Run a daily plan with JUnit or TestNG](daily.md#junit-and-testng) with
`lesstests daily-jvm --runner junit --plan daily.json -- mvn test`.

## known-bugs

`known-bugs` counts how many hand labelled faults each saved version of a `select` run keeps. It reads the recording, the saved `selection/selection.json` and a labels file. It runs no test, makes no new pick and needs no RESTCov.

```bash
uv run lesstests known-bugs --recording runs/petstore-single --labels labels/petstore-single.json
```

| Option | What it does |
|---|---|
| `--recording` | A recording with a saved `select` run |
| `--labels` | The labels file of this suite, see below |
| `--selection` | Another `selection.json` than the one in the recording, such as one kept from an earlier run |
| `--out` | The output folder, by default `known-bugs` in the recording |

The report has one row for the full suite, one for Selected at each budget and one for each baseline at each budget. A baseline with several draws shows the mean with the lowest and highest draw, to two decimals. A run of `select --objective tests` gives one row for its minimum cover.

* A version keeps a fault when it keeps at least one test that shows it. Two kept tests with the same fault count once.
* The outcome of a kept test in the recording does not count. A label says what a person saw, and a test with a fault label may pass in a later recording. The report names those tests.
* A fault column never rises above the full suite row, so the full suite row is the base of every count.

### The labels file

One JSON file per suite. Every test id is the id in the recording, such as `generations.Auth.authBothEmpty`.

```json
{
 "about": "Hand labels of the failing tests, grouped into distinct faults.",
 "fault_labels": ["Bug"],
 "groupings": ["as made", "pairs joined"],
 "tests": {
  "generations.Auth.authBothEmpty": {"label": "Bug", "faults": {"as made": "RB-S-02", "pairs joined": "RB-S-01"}},
  "generations.Auth.authEmptyPassword": {"label": "Bug", "faults": {"as made": "RB-S-03", "pairs joined": "RB-S-01"}},
  "generations.Booking.createBookingNoBody": {"label": "Wrong Input", "note": "the test sends an empty body"}
 }
}
```

| Key | What it holds |
|---|---|
| `fault_labels` | The labels that mark a real fault of the service. Every other label marks a test that fails for another reason. |
| `groupings` | The names of the ways the faults were grouped. One name is enough. Two or more let one file hold a fine and a coarse grouping. |
| `tests` | One entry per labelled test. A test without an entry has no label. |
| `label` | The label of the test, as free text. The report gets one column per label. |
| `faults` | Only for a test with a fault label: the id of the distinct fault it shows, once per grouping. Tests that show the same fault share the id. |
| `note` and `about` | Free text. The tool does not read it. |

The file is checked when it is read. The command stops and names what is wrong when:

* a labelled test is not in the recording
* a test names a fault but has no label, or has a label that marks no real fault
* a test has a fault label and names no fault under one of the groupings
* a test names a fault under a grouping that `groupings` does not list
* a test is named twice
* `fault_labels` or `groupings` is empty or repeats a name, or the file has a key the format does not know

## merge

Check `merges.json` in the output folder for the attempts and the accepted
tests. If none were accepted, Select + Merge can have the same tests as Select.
The plan still works with `bench`.

`merge` takes `--rounds` (default 4) and `--env-file`. It refuses an `--out` inside the recording, since the recording's project copy is the source of every merge. A copy that doesn't compile only drops itself.

When a merge resumes, each round checks the source of the generated tests before reusing its records. Use a new `--out` if that source changed, if an older round has no source hashes or if the previous plan kept tests that are no longer in the merge.

## plan

Use another output folder if it already holds merge results or a benchmark of another plan.
You can repeat the same plan over a matching benchmark.

`plan` takes `--out` and writes the folder `bench` reads, with Original and Select only. It also accepts [`--prerequisites`](#keeping-prerequisites).

## bench

When you resume, the old report moves to a `previous-*` folder. Saved runs and coverage dumps
stay in place. The report counts failed attempts only for the rounds you requested.

`bench --plan` reads a folder of `merge` or `plan`. `--merge` still works.

In the plan or merge folder, `plan.md` gives the predictions and
`bench/report.md` gives the measured results with the default output path.
Record runs tests in isolation. Bench runs each version as a suite, so its
outcomes, requests and coverage can differ.

Both `merge` and `plan` pick the Select row from the recording. You can run
either without first running the budget study with `select`.

The “Value items kept” column in the plan counts observed values of documented
query and header parameters. It skips blank query values, path IDs and body
fields. This count can include values with no enum or boolean restriction,
so it can differ from the parameter value count in `coverage`.

| Option | What it does |
|---|---|
| `--rounds` | How many rounds to run (default 10) |
| `--warmup` | How many Original runs come before the first round (default 1) |
| `--out` | The benchmark folder, by default `bench` in the merge or plan folder |
| `--no-code-coverage` | Runs a plan without the agent, such as to time what the agent costs |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

`bench` keeps the runs it already made, so a stopped benchmark resumes. It refuses a folder that holds runs of another plan, and a folder with runs that had the agent switched the other way.

## faults

List the response changes that the proxy could have made in the recording. The example uses the PetStore recording from the full run above.

```bash
uv run lesstests faults --recording runs/petstore-single --out runs/families.json
```

| Option | What it does |
|---|---|
| `--recording` | Read the saved tests and the API description named in the recording |
| `--out` | Write a JSON array with one entry per family and the IDs of all tests that received a matching response |
| `--kept` | Read one kept test ID per line and print how many families lost every receiver |

## fault-plan

Draw a schedule without starting a service. Only tests that passed with no proxy errors can enter it.

```bash
uv run lesstests fault-plan --recording runs/petstore-single --size 20 --seed 25 --test-limit 3 --out runs/fault-plan.json
```

| Option | What it does |
|---|---|
| `--recording` | Read the same recording used by `faults` |
| `--out` | Write the ordered families, chosen tests and cost estimate to this JSON file |
| `--size` | Maximum number of families to draw, at least 1 |
| `--seed` | Reproduce both draws on the same recording (default 25) |
| `--test-limit` | Maximum number of distinct tests to try per family, at least 1 (default 3) |

## fault-run

Run the saved schedule against PetStore, VAmPI, Restful Booker or Fineract. Spell out `--live` in full. Without it the command prints the estimate and exits before starting the service.

```bash
uv run lesstests fault-run --plan runs/fault-plan.json --out runs/fault-results --gate --live
```

| Option | What it does |
|---|---|
| `--plan` | Read a saved fault plan. A family in it may carry a rule for one case, see [the output page](output.md). |
| `--out` | Write results outside the recording. Use the same folder to resume a matching run. |
| `--live` | Start the service and execute the tests |
| `--gate` | Stop new executions if all first 20 family verdicts are `unresolved` or at least 18 of them are `client error` |
| `--env-file` | Read `NAME=value` lines for the tests |

## cases

List the request cases of one recording that another recording never sends. The example compares a recording with a recording of a rewritten suite.

```bash
uv run lesstests cases --original runs/petstore-single --new runs/petstore-rewrite
```

| Option | What it does |
|---|---|
| `--original` | The recording whose cases must stay |
| `--new` | The recording that should still send them |
| `--removal` | Also prints what removal of whole original tests keeps at the new recording's request count |
| `--draws` | How many random fills to draw with `--removal` (default 30) |
| `--seed` | The seed of the random fills (default 1) |
| `--subject` | Whose origins to use for both recordings, by default the subject in the original recording's `meta.json`, even when the new one names another |

It prints one line per lost case. When the new recording sends the same operation, command and status, the line only names the inputs that differ from the closest such request. Each line ends with the test and request number in the original that sent the case. The last line counts the cases. A credential shows as `(hidden)`, and so does every value after it. The query names and the test stay visible.

```text
POST /pet -> 200 status="sold" [new sends "available"]  [PetTest.addSoldPet #1]
GET /pet/findByStatus -> 400 ?status="unknown"  [PetTest.findByBadStatus #1]
12 original cases, 10 kept, 2 lost, 3 new
```

An input in angle brackets, like `<id 1 from the run>`, stands for a value the run made. The command uses the origins of the subject, and says so on stderr when the original names a subject the tool does not know or its `meta.json` can't be read. It exits with 1 when a case is lost and with 0 when none is. It refuses a folder that has neither `meta.json` nor `tests/`. It warns when a recording holds tests that did not pass, since their traffic stops early.

With `--removal` three lines follow the count. They give the cases the new recording keeps with its requests, the best set of whole original tests within the same requests, and the median and best of the random fills.

```text
At 48 requests the new recording keeps 10 of 12 original cases.
Most cases that whole original tests keep within 48 requests: 9 cases with 5 tests and 46 requests
30 random fills within 48 requests: median 7 cases, best 9
```

## hooks

Say where the requests of a recording come from, without running anything. It needs a recording whose exchanges have times, which `record` writes since this version, and a [frame file](output.md#the-frame-file) from a helper that watched the same run.

```bash
uv run lesstests hooks --recording runs/fineract --out runs/fineract-hooks.json
```

| Option | What it does |
|---|---|
| `--recording` | The recording |
| `--frames` | The frame file, by default `frames.jsonl` in the recording |
| `--margin-ms` | How close to a frame edge a request counts as near one, from 0 to one hour (default 5) |
| `--out` | Also write the counts, every hook and the candidates to this JSON file. It refuses the frame file, `meta.json`, any record or a link to one of them, and a new `.json` file in `tests/`. |

It prints the requests per place, the share that hooks around a test sent and one line per hook of each class or module with its calls and requests. A candidate is a hook around a test that sent at least one request.

## answers

[Compare the stable answers of recorded tests](answers.md) with `lesstests answers`.

## looks

Find changes to API answers that make one test fail. After the [quick start](quick-start.md), run

```bash
lesstests looks --recording run/suite.jsonl --out observed \
    --run 'python -m pytest -q {tests} --junitxml={report}'
cat observed/looks.md
```

A suite that calls its app in process, such as `TestClient`, `Supertest(app)` or MockMvc, cannot use `looks`,
since its requests never reach the replay.

The counter tests read the port from `API_PORT`. Use `--port-env NAME` for another name or
`--url-env BASE_URL` for a full HTTP URL. The runner must use this address for every API call.
Use the same `--run`, `--ids`, `--cwd`, `--timeout` and report options as [repair](#repair).
For example, the JavaScript helper takes `--ids junit` and
`--run 'node "$JS" mocha --file {file} --report {report}'`.

By default a local service gives each test its recorded answers. It guesses JSON or plain text
and lacks the original headers, including cookies and redirect targets. For tests that need these,
add `--upstream 8000` to forward to a running test API. **This repeats real writes.** Use a disposable
server and `--before './reset-api'` to reset it before each run. Point the reset command directly at
the server. The address given to the tests leads through the proxy.

1. Only passing tests with requests enter. Each must pass alone twice with unchanged answers.
   A mismatch, a failure, a skip, an error or a missing report excludes that test.
2. Both modes require the same requests in order, matching method, path, sorted query parts
   and body bytes after gzip decoding. Live replies must have the recorded status.
   A random input, a changed id used later or an early stop can cause **replay diverged**.
   Such a run never counts as a check, even if the test failed.
3. Each run changes one answer. It tries a status, wrong values, missing fields, empty lists
   and an empty body for nonempty bodies the JSON editor cannot read. A path through an array
   changes all matching elements together. The tool tries groups of fields at one depth and splits
   groups that fail, diverge or end in an XML error or skip in half. Only a failure on a single change counts.
4. `--max-runs` defaults to 200, including both unchanged runs. The tool admits tests in recording
   order while it can reserve a first change for each. It takes turns among those tests until the
   budget runs out. The parts of a group that ended in an error or skip wait for the other groups. If the
   budget runs out, the output says how many changes were never tried alone.
   Passing groups may hide checks when changes cancel each other out.
5. After all other changes, each `null` gets the text `changed` in its place. This finds a check like
   `body.get("error") is None`. A client that reads a number or a date there can fail for that reason alone.
   The report calls this change `wrong value.null`.

The new output folder holds `looks.md`, `looks.json` and the logs in `runs/`. The reports include
exclusions, changes left untried and the answer number, operation, status, path and change for each
failure. A null path component stands for an array position. An empty path means the whole answer.
A single change that ends in an XML error or skip cannot be judged. JUnit reports most exceptions that way.
The output counts these changes and the exit code stays 0. If a run leaves no report, a broken one or
one that does not fit the requested test or the exit code, the command still writes both files. It then
ends with exit code 1 and says how many changes had no usable report.
A failure can still come from setup, parsing or a flaky test. Even a passing test can check something the change missed.
Keep reports and logs private, just like the recording.

### Compiled JUnit Jupiter tests

Use `--junit-classpath` instead of `--run` to run a compiled project without a build command per change.
Use a JDK from 17 onwards. Put the test and application classes, resources, dependencies, JUnit Jupiter
API and engine, and JUnit Platform launcher on the test classpath. For example, with Maven and
a launcher dependency in the project, run

```bash
mvn test-compile dependency:build-classpath -Dmdep.outputFile=target/test-path
lesstests looks --recording run/suite.jsonl --out observed --url-env BASE_URL \
    --junit-classpath "target/test-classes:target/classes:$(cat target/test-path)"
```

Use the `Class#method` ids from the [JUnit listener](jvm.md#use-a-proxy).
Relative paths start at `--cwd` or the current folder. The tool compiles its helper once in a
temporary folder and starts a fresh JVM per run. It disables parallel Jupiter execution.
All invocations of a parameterized method count together. A failure only counts if the selected
method appears on the assertion stack. A skipped row, an abort, a fixture failure, an exception,
an empty factory or a missing or overloaded method leaves the run unjudged. A dynamic test or
an asynchronous assertion can lack the method on its stack. Use `--run` if you need a different
engine, build settings or a custom launcher.

## repair

When you repeat a repair in the same folder, the earlier result and numbered run folders move
into a new `previous-*` folder. This keeps the old evidence separate even if the new runner fails.

A [pick](any-suite.md#reduce) can leave out a test that sets up the next one. `repair` runs the pick with your runner and tries to [restore missing tests](quick-start.md#run-the-suite-and-check-the-pick).

```bash
uv run lesstests repair --order runs/vault/reduced/order.txt --kept runs/vault/reduced/cover.txt --out runs/vault/repair \
    --run 'pytest {tests} -p no:randomly --junitxml={report}' --cwd /path/to/suite \
    --before 'docker compose down -v && docker compose up -d --wait' --scope '^(.*)::' &&
    cat runs/vault/repair/repaired.txt
```

| Option | What it does |
|---|---|
| `--order` | Every test id of the suite in the order the suite runs them, one per line |
| `--kept` | The picked test ids, one per line, such as a list written by `reduce` |
| `--run` | A shell command that runs a list and leaves a JUnit XML report. `{tests}` becomes the quoted ids, `{file}` a file with one id per line, and `{report}` the path of the report. Use `{reports}` instead for a fresh folder of [JVM reports](jvm.md) named `TEST-*.xml`. |
| `--before` | A shell command that runs before every run, to give it a fresh server. Without it state can leak from one run into the next. |
| `--cwd` | The folder both commands run in |
| `--scope` | The first group in the regular expression names the scope, or the whole match if there are no groups. Unmatched ids share a scope. By default all tests share one scope. |
| `--ids` | How the report names a test: `pytest` (the default) for node ids, or `junit` for `Class#method` |
| `--repeats` | How often each full list runs (default 2) |
| `--max-runs` | Stops starting runs after this many. It needs at least the number of `--repeats`. |
| `--timeout` | The seconds one run may take, and the reset command too. Past it the whole process group is killed. |

### How repair works

1. The tool runs the pick `--repeats` times. It tries to repair tests that fail, error or skip every time. Intermittent failures still count in the final checks. A test that passes only after a retry counts as red when the full run did not need that retry. If the full run needed one too, the test stays green with a warning. This works for pytest, Maven, Gradle and the helpers in these guides. With your own `--run` command the report has to show the earlier attempt.
2. It tries earlier dropped tests for each red test in run order. With `--scope`, each trial runs the kept tests and candidates in that scope. Otherwise it runs the whole pick and tries candidates from the same file or class first, if the id names one. Trying all earlier candidates next can cost one extra run. Repair halves groups and keeps a group only if the target, added tests and previously passing tests pass. It can miss a smaller alternative. It repairs one red test at a time and only with tests that ran before it. If a fixed test makes a later test fail and only a dropped test in between would clean up, the list stays red and the exit code is 1. Add that test to the list by hand then.
3. If an earlier repair added tests in this scope, it checks whether the red test now passes before adding more.
4. If the list changed, it runs it `--repeats` times. Otherwise it reuses the first checks. Incomplete checks with no observed failure give an unverified verdict.

Use `&&` as above to take the next step only if every final check passed.
A red or unverified list gives exit code 1. You can still inspect the list and the summary.
Without the recording, `repair` prints red test ids as they are. If an id holds a password or token, keep the output private.
If no initial run gives a usable report, for example because a test ended the whole process,
the tool adds all dropped tests back once. If that run has a report, it looks for the few
dropped tests that the pick needs. If not, it stops and only the run logs are available.
A test without a result in the report never counts as passed.

Some runs cannot be used and say nothing about a missing test. Repair then runs the list once more.
It prints the exit code, the reason and the output file, such as `Run 1 did not count, exit code 78.`
The result names such a run of the final list too, for example `green in 2 of 3 runs, 1 run did not count`.
The exit code is 0 if the list was green in all `--repeats` runs that count.
If that run cannot be used either, it stops and prints the reason and the path of `output.txt`.

| What the run shows | What `repair` and `auto` do |
|---|---|
| A wrapper refuses the run, for example because tests overlap (exit code 78) | Stop after one repeat. Once a list has given a result, a refused list is only a failed trial |
| The command does not exist, or pytest exits with code 4 or 5 | The same |
| In `auto`, a Maven or Gradle build fails before any test ran. `repair` with your own command cannot see this and treats it as a missing report | The same |
| All listed tests pass but the command fails, for example on a coverage limit | Stop after one repeat, also later in a search. More tests can lift the coverage, so a search would add tests that no test needs |
| A listed test has no result, the report is missing or broken, or the time is up | Add dropped tests back. A test can end the process or wait forever because an earlier test is missing |
| A listed test failed, also in a hook that the runner counts for that test | Repair that test |

If a run takes longer than the tests of the recording did, and at least a minute, `repair` says so once and names
the output file. It does not stop the run. A connection, thread or process that stays open can keep a runner waiting
forever, so set `--timeout` in CI. `auto` has no such option, so give its CI job a time limit. This happens when the pick leaves out the test or class whose last hook closes it:

* pytest waits for a normal thread or a `multiprocessing` process that a class or module hook should stop. Start and stop it in one session fixture.
* PHPUnit waits for a child process that `popen` started.
* Go waits 60 seconds for a child process that writes to the test output, and then fails. Start and stop it in `TestMain`.

The helpers for Jest, Mocha and `node:test` do not wait for an open server. If the pick leaves a client connection
open, such as one to a database, the run does not count. Repair then looks for the dropped test that closes it.

A timeout leaves the runner's output and the time limit in `output.txt`. Raise `--timeout`
if the suite needs longer. A missing report without a timeout means you should check `--run` first.

| File in `--out` | What it holds |
|---|---|
| `repaired.txt` | The picked list with every added test, in run order |
| `repair.json` | The red tests, and per red test the candidates, the added tests and the runs it took, plus the red tests of the final runs. `final_runs_not_counted` has a line for each run of the final list that could not be used. After a search for a report, `no_report_without` names the tests it added. |
| `runs/run-001/` ... | Per run the list, the runner's output and its report |

* With one needed test among `c` candidates the loop needs about `1 + 2 log2(c)` runs. A fix that needs several tests can need many more.
* `repair` supplies ids in recorded order. If a single report shows another order, it prints one line. Check that your runner respects the order. A different order can break the pick.
* A green test after a repair is not proof that it passes for the right reason. An added test can also just leave something behind that makes the check pass.
* A test of the list that is missing from the report makes the run count as no result. In the loop that counts as red.
* If the report shows that a dropped test also ran, `repair` and `auto` stop and name it. A path in the pytest `addopts` or a `--run` without `{tests}` and `{file}` can cause this. Such a run says nothing about the list alone.
* If all requested tests pass but the command exits with an error, check the named log. Turn off any coverage limit for this command if the smaller list cannot meet it.

## Run the finished list

`repaired.txt` holds one test id per line. After `auto` it is `run/checked/repaired.txt`. Your tests stay as they are,
so you give the list to the runner each time. In the JavaScript command `tests` stands for the arguments of your own suite.

| Runner | Command |
|---|---|
| pytest 8.2 or newer | `python -m pytest @run/checked/repaired.txt` |
| Jest, Vitest, Mocha, `node:test`, Playwright | `node "$JS" "$RUNNER" --file run/checked/repaired.txt -- tests` with [these variables](javascript.md#check-the-pick) |
| Maven | `mvn test -Dtest="$(paste -sd, run/checked/repaired.txt)"`, with several modules [add one option](jvm.md#check-the-pick) |
| Gradle | `LESSTESTS_TESTS="$PWD/run/checked/repaired.txt" ./gradlew -I run/lesstests.gradle test --rerun-tasks` |
| Postman | [Export a smaller collection](postman.md#check-the-pick-and-export-it) and run that with Newman |
| Other runners | The command stands below the check of the pick in [your guide](README.md#what-do-you-use) |

**In a CI job.** Run the list on each push and the full suite at night and before a release.
Copy the list out of the private run folder, for example to `kept-tests.txt`. Read it first, since a test id can hold a secret.
Commit that file and give its name to the command. The job needs the same setup and API as your full suite. It also needs
lesstests for each command that starts with `python -m lesstests.suite` or uses `$JS`. For Gradle, commit `run/lesstests.gradle` too.
For sbt, let the job build `lesstests.jar` with the `watch` command of [its guide](jvm.md#scalatest-with-sbt).

A fixed list never runs a new test. For pytest, Jest, Vitest, Mocha, JUnit and TestNG use a
[daily plan](daily.md), which does. With another runner, record again after you add, rename or move tests.

## boundary

Try boundary values in a list of tests kept from a Java recording. Use a disposable local API.
The recording must reset before every test. Put one recorded test id per line in `kept.txt`.
The command needs [RESTCov](setup.md#what-to-install) and the original API description.

```bash
uv run lesstests boundary --recording runs/petstore-single --kept kept.txt --out runs/edges
uv run lesstests boundary --recording runs/petstore-single --kept kept.txt --out runs/edges --live
```

The first command prints the budget and skipped values. It stops at the first missing run.
If all the runs are stored it writes the report without starting a service.
The second command starts the service for missing runs and can change its data.
Spell out `--live` in full. See [Boundary values](boundary.md) for what gets tried and kept.

| Option | What it does |
|---|---|
| `--recording` | Read a folder made by `record` |
| `--kept` | Read the text file of kept tests |
| `--out` | Write the [report and logs](output.md#the-boundary-folder) outside the recording |
| `--store` | Share a folder of runs across reports for one recording. The default is `runs` in the output folder. |
| `--random SEED` | Try one seeded valid value per candidate instead of its edges |
| `--two-way` | Translate matching values in answers and later requests |
| `--final-runs N` | Check each kept test with all its accepted changes this many times. The default is 3. |
| `--list-items N` | Consider only the first N items in each JSON array |
| `--live` | Start the local service when needed |
| `--restcov` | Path to `restcov.py` if `LESSTESTS_RESTCOV` is unset |
| `--env-file` | Read test settings from a file of `NAME=value` lines |
