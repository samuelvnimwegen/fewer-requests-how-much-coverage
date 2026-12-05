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

## hooks-import

Turn a run of one of the two research helpers into a recording with a frame file. `--helper java-agent` reads `hoist-events.tsv` and `proxy.jsonl`, and `--helper pytest-plugin` reads `events.jsonl` and `exchanges.jsonl`.

```bash
uv run lesstests hooks-import --helper pytest-plugin --run runs/qdrant-observe --out runs/qdrant
```

* The import reads only the rows of the two helper versions it knows. Any other event kind, phase or row shape stops it with the line, such as the `setUp` and `leftover_threads` rows of a newer pytest plugin, since a guess would give a wrong split.
* It then stops when tests ran but no frame is a test body, when a frame has no hook or test name, or when every request sent during a test body falls under `shared`. Each of these means it misread the trace.
* Each exchange lands in the record of the test that started last before it, counting every run of a test. `hooks` ignores which record holds it. Requests that got no answer are left out.
* A test keeps its worst outcome over all its runs. JUnit's `ABORTED` counts as skipped.
* A JUnit constructor counts as `shared`, since the agent logs it before its test starts. A `skip` row says the agent left a hook out, so it makes no frame. A class leaves the class stack when it ends, even on another thread.
* A pytest node id becomes a test id like `t.test_a::T.test_b[0%2E5]` for `t/test_a.py::T::test_b[0.5]`. A `%`, `.`, `/` or `:` in a name is written as `%25`, `%2E`, `%2F` or `%3A`, so two cases never share an id and every id turns back into its node id. A fixture setup that the plugin suppressed ran no code, so it makes no frame.
* The import stops before it writes anything when a frame ends before it starts, ends without a start, starts again before it ends, never ends or ends for another test than it started for. It also stops when a run of a test or a class never finished, two tests overlap, an end without a test id finds no container with children on its thread, or a time is not a whole number, so a run that was cut off never imports.
* It builds the recording in `.<name>.importing` next to `--out` and first removes such a folder left by a killed import. It claims `--out` with an empty folder before the rename, so it never replaces a folder someone else made.
* A pytest run in which some collected tests never ran stopped early or was cut off, and the two look the same in the events. The import refuses it and says so. `--stopped-early` imports the tests that ran, which is right after `pytest -x` or `--maxfail`. It still needs a failed test, since a kill leaves none.
* A test id longer than 200 bytes gets cut and ends in a hash, so it fits in a file name. Such an id does not turn back into its node id.

What the import can't tell apart:

* JUnit dynamic tests, test templates and parameterized tests share the id of their method, so they make one record with the worst outcome. Each run still needs its own end.
* A disabled test never starts, so it gets no record.
* A doctest in a `.py` file imports like any test. A doctest in a text file has no `.py` path, so the import refuses it.
* Tests that run at the same time are refused, since the agent can't pair their ends with their starts.
* The newer pytest plugin with unittest `setUp` and `tearDown` rows is refused, not read.
