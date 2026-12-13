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
uv run lesstests compare --base runs/single-every --other runs/single-writes --noise runs/single-every runs/single-every-2 --out compare.json
```

A test differs when its outcome differs, when its list of method, path and status differs, or when a field of an answer body differs. The query pairs of a path are sorted first, since a client may send them in any order. `--noise` takes two runs of the base policy in the same order. The body fields that differ between those two, such as a server time, are left out for that test, in the same answer of the test and in every item of a list. A field that is noisy in the first answer still counts in the second. A test whose outcome or calls differ between the two noise runs is listed as unstable.

## select

`select` reuses the saved coverage until the recording changes.

| Option | What it does |
|---|---|
| `--budgets` | The percentages of the suite to keep (default `75 50 25`), or `cover` for the smallest size that covers every RESTCov item the pool can reach |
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

`select --objective tests` writes the chosen tests under `groups.Select.tests` in `selection/selection.json`. Budgets, draws and seeds belong to the fixed budget study. With `--passing-only`, only passing tests may be picked. The full recording still defines the required coverage, so a cover can be infeasible.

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

## cases

List the request cases of one recording that another recording never sends. The example compares a recording with a recording of a rewritten suite.

```bash
uv run lesstests cases --original runs/petstore-single --new runs/petstore-rewrite
```

| Option | What it does |
|---|---|
| `--original` | The recording whose cases must stay |
| `--new` | The recording that should still send them |

It prints one line per lost case. When the new recording sends the same operation, command and status, the line only names the inputs that differ from the closest such request. Each line ends with the test and request number in the original that sent the case. The last line counts the cases.

```text
POST /pet -> 200 status="sold" [new sends "available"]  [PetTest.addSoldPet #1]
GET /pet/findByStatus -> 400 ?status="unknown"  [PetTest.findByBadStatus #1]
12 original cases, 10 kept, 2 lost, 3 new
```

An input in angle brackets, like `<id 1 from the run>`, stands for a value the run made. The command always uses the default origins. It exits with 1 when a case is lost and with 0 when none is. It refuses a folder that has neither `meta.json` nor `tests/`. It warns when a recording holds tests that did not pass, since their traffic stops early.
