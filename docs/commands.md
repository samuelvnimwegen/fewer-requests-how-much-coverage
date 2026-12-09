# Commands

## A full run

PetStore, with Merge:

```bash
uv run lesstests record --project /path/to/petstore --suite single-agent --out runs/petstore-single
uv run lesstests coverage --recording runs/petstore-single
uv run lesstests select --recording runs/petstore-single
uv run lesstests merge --recording runs/petstore-single --out runs/petstore-single-merge
uv run lesstests bench --merge runs/petstore-single-merge --rounds 10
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
| `--subject` | `petstore` (the default), `google-drive` or `fineract` |
| `--suite` | `single-agent` or `multi-agent`, or `integration-tests` for Fineract |
| `--only` | Records only the tests whose id matches a regular expression, which is handy for a first try on a few classes. A later run without `--only` on the same folder records the rest. |
| `--code-coverage` | Runs the server with the JaCoCo agent |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

* `record` picks up where it stopped when it runs again on the same folder. It stops if the subject, suite, project, spec or image differ from the first run, or if a recorded test left the suite.
* The project is copied without its `target/` and `.git` folders, or `build/`, `.gradle/` and `.git` for Gradle, so `--out` must be outside it.
* TestNG tests need `@Test` on each method. A class level `@Test` stops the run.
* A recording made with `--code-coverage` and one made without it never resume into each other. `coverage`, `select`, `merge`, `plan` and `bench` count code coverage whenever the recording has it.

## select

`select` reuses the saved coverage until the recording changes.

| Option | What it does |
|---|---|
| `--budgets` | The percentages of the suite to keep (default `75 50 25`), or `cover` for the smallest size that covers every RESTCov item the pool can reach |
| `--traffic` | With `--budgets`, the traffic families that count as items next to RESTCov, such as `disagreements`, see below |
| `--draws` | How many random suites per budget (default 30) |
| `--seed` | The seed of the random draws |
| `--passing-only` | Limits every pick to tests that passed alone |
| `--filling-rule` | How the places a cover leaves free get filled (default `fewest-requests`), see below |
| `--objective tests` | Picks the fewest tests that keep every item, see below |

### Filling a leftover budget

With `select --filling-rule most-new-values`, Select keeps the smallest cover and spends the remaining places on request fields, values and statuses the kept tests haven't shown. `most-different` looks for request and response patterns outside the span of the kept tests. `random-fill` samples the remaining tests with the study seed. The two traffic rules break tied scores by full test ID. `cover-twice` gives as many items as possible a second hit and breaks ties by fewer requests. If the cover exceeds the budget, Select keeps the most items possible within that budget. The default, `fewest-requests`, uses the original solver at every size.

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
| `breaks` | An exchange of a red test broke a rule of the API description on one operation. See below. |

`select --objective tests` writes the chosen tests under `groups.Select.tests` in `selection/selection.json`. Budgets, draws and seeds belong to the fixed budget study. With `--passing-only`, only passing tests may be picked. The full recording still defines the required coverage, so a cover can be infeasible.

### Keeping one red test per disagreement

A red test says that the service and the test disagree. RESTCov sees only the traffic, so a red test that reaches the same items as a green one can go. With `--traffic disagreements`, Select reads the failed check of every red test from the report in the `testng/` folder of the recording, and keeps at least one test for each distinct check.

```bash
uv run lesstests select --recording runs/petstore-single --traffic disagreements --budgets 75 50 25 cover
uv run lesstests select --recording runs/petstore-single --objective tests --traffic disagreements
```

The first command is the budget study with one more kind of item. At a percentage, Selected keeps the most RESTCov items and disagreements together. At `cover` it keeps all of them that the pool shows. Any family can be given this way. `--objective` and `--traffic-share` still belong to the minimum cover alone. The second command is that minimum cover.

How an item is made:

* The report is `testng-results.xml` from TestNG, or a `TEST-*.xml` file in the JUnit XML format.
* The expected and the found value come from the message, such as `expected [400] but found [404]`. Words in front of them are left out. A message with no such pair gives the exception and its message as the found value.
* The operation is that of the last request the test sent, since a failed check stops the test. A red test that sent no request has no item. A teardown that sends requests after the failure moves the item to the wrong operation.
* Ids and made up values are masked, so two tests that differ only in those share one item. A UUID, a date or time and a run of four or more digits get a fixed word. So does every value of four or more characters that the test sent in a path, a query or a JSON body. Three digits stay, so a status code keeps its meaning.

With `--passing-only` no red test can be picked, so no disagreement is kept.

### Keeping red tests whose traffic breaks the API description

A red test whose service answers against its own API description may show a fault of the service and not of the test. With `--traffic breaks`, Select checks every exchange of every red test against the description named in `meta.json` and keeps at least one red test for each operation and broken rule.

```bash
uv run lesstests select --recording runs/petstore-single --traffic breaks --budgets 75 50 25
```

| Rule | An exchange breaks it when |
|---|---|
| `unlisted-status` | the answer has a status the operation does not list. A `default` answer lists every status, and `2XX` lists its class. |
| `missing-required` | the answer is 2xx while the request lacks a required query, header or path parameter, or a required body. |
| `unlisted-value` | the answer is 2xx while a parameter value or a JSON body value lies outside its `enum`. |
| `missing-key` | the answer is 2xx while the request carries none of the allowed sets of security keys. Only the presence of a key counts. An `apiKey` scheme names its header, query or cookie. Every other scheme counts as the `Authorization` header. |
| `answer-schema` | the answer body breaks the schema its status has. A JSON body is checked as JSON and a `text/` body as one string. An empty body, an XML body and a JSON body that does not parse are not checked. |

Limits:

* The description is OpenAPI 3 or Swagger 2. Every local `$ref` is followed.
* The schema check knows `type`, `nullable` (and `x-nullable`), `enum`, `properties`, `required`, `additionalProperties`, `items`, `allOf`, `anyOf`, `oneOf` and the size limits. It skips `format`, `pattern` and `uniqueItems`.
* Form fields are not read, so a required form field always counts as sent.
* A request that matches no operation breaks nothing.
* Only red tests give items. Green tests are still checked, and the report counts per rule the red and the green tests that break it. A green test there passes while an answer breaks the description, so its checks may hold a fault of the service in place.

A description that is loose or wrong makes many answers look like breaks. A break says the service and its description disagree. It does not say which of the two is wrong.

## merge

`merge` takes `--rounds` (default 4) and `--env-file`. It refuses an `--out` inside the recording, since the recording's project copy is the source of every merge. A copy that doesn't compile only drops itself.

## plan

`plan` takes `--out` and writes the folder `bench` reads, with Original and Select only.

## bench

`bench --plan` reads a folder of `merge` or `plan`. `--merge` still works.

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
| `--out` | Write one JSON row per family with the IDs of all tests that received a matching response |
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

Run the saved schedule against PetStore or Fineract. Spell out `--live` in full. Without it the command prints the estimate and exits before starting the service.

```bash
uv run lesstests fault-run --plan runs/fault-plan.json --out runs/fault-results --gate --live
```

| Option | What it does |
|---|---|
| `--plan` | Read a saved fault plan |
| `--out` | Write results outside the recording. Use the same folder to resume a matching run. |
| `--live` | Start the service and execute the tests |
| `--gate` | Stop new executions if all first 20 family verdicts are `unresolved` or at least 18 of them are `client error` |
| `--env-file` | Read `NAME=value` lines for the tests |
