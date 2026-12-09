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

VAmPI and Restful Booker work the same way as PetStore for `record`, `coverage` and `select`. Use `--subject vampi` with the `vampi-ACM` project or `--subject restful-booker` with the `restfulBooker` project. `merge` runs on them but finds nothing to merge, since it only joins tests that send one request, and every VAmPI test also sends `/createdb`.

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
| `--suite` | `single-agent` or `multi-agent`, or `integration-tests` for Fineract |
| `--only` | Records only the tests whose id matches a regular expression, which is handy for a first try on a few classes. A later run without `--only` on the same folder records the rest. |
| `--code-coverage` | Runs the server with the JaCoCo agent |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

* `record` picks up where it stopped when it runs again on the same folder. It stops if the subject, suite, project, spec or image differ from the first run, or if a recorded test left the suite.
* The project is copied without its `target/` and `.git` folders, or `build/`, `.gradle/` and `.git` for Gradle, so `--out` must be outside it.
* TestNG tests need `@Test` on each method. A class level `@Test` stops the run.
* The single agent suites of VAmPI and Restful Booker do not compile as they were shipped. The copy gets two mechanical fixes. VAmPI files get the `java.util.Map` and `java.util.HashMap` imports they lack, and the Restful Booker classes take the names of their files, so `AuthTest` in `Auth.java` becomes `Auth`. The project itself stays as it is.
* A recording made with `--code-coverage` and one made without it never resume into each other. `coverage`, `select`, `merge`, `plan` and `bench` count code coverage whenever the recording has it.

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

Run the saved schedule against PetStore, VAmPI, Restful Booker or Fineract. Spell out `--live` in full. Without it the command prints the estimate and exits before starting the service.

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
