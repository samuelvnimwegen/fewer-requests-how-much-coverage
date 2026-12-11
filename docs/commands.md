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

## score-handin

Check a suite that was handed in from outside the tool, such as a blind rewrite by a model. The command reads the folder and its manifest and names every problem in one error. It then asks the system for a live runner. No system has one yet, so every system answers "live scoring of a handed in suite is not supported yet". Scores come from an outside scorer and go through `arm-table`.

```bash
uv run lesstests score-handin handins/booker-opus-1
```

The manifest says what the suite is and how it may be scored.

```json
{
  "system": "booker",
  "model": "opus",
  "run": 1,
  "level": "could not",
  "limits": {"tests": 9, "lines": 125, "line_length": 140},
  "size": {"tests": 8, "cases": 8, "lines": 96, "long_lines": 0},
  "fault_sets": [
    {"name": "mutants", "origin": "made here", "made_by": "K27 Booker sample, seed 27"}
  ]
}
```

* `level` is `could not` when the maker had no way to read a fault, and `did not` when an auditor read the session and found no fault in it.
* `limits` may also hold `cases`, for a design that limits the cases as well as the test methods.
* `size` is what the size script of the kit counted. `tests` counts test functions or methods, `cases` counts what runs, `long_lines` counts lines over 140 characters, and `longest_line` is the longest line. Where `longest_line` is known, the line length check uses it.
* `origin` is `made here` for faults made inside this work and `public` for faults of a public benchmark. A public fault set is counted but never decides a verdict.

## arm-table

Read the scores an outside scorer wrote, read the kill tables of the old tests, apply the reading rule of the K27 design and write one Markdown table.

```bash
uv run lesstests arm-table runs/booker-study.json --out runs/booker-arms.md
```

| Option | What it does |
|---|---|
| `study` | The study file, described below |
| `--out` | Write the table to this Markdown file |
| `--picks` | Random picks of old tests at the size limit (default 1000) |
| `--seed` | Seed of the random picks (default 27) |

The study file names everything the table needs. Relative paths start at the folder of the study file.

```json
{
  "system": "booker",
  "limits": {"tests": 9, "lines": 125, "cases": 9},
  "pool": ["old test 1", "old test 2"],
  "registry": "REGISTRY.tsv",
  "fault_sets": [
    {"name": "mutants", "origin": "made here", "made_by": "K27 Booker sample", "kills": "faults/table.json", "format": "rows", "only": "faults/sample.json"}
  ],
  "scores": [
    {"path": "scores/booker-control-old33", "format": "booker", "kind": "old suite"},
    {"path": "scores/booker-opus-1", "format": "booker"}
  ],
  "selection": "selection.json"
}
```

* `system` is `fastapi`, `booker` or `fineract`, the systems of the K27 design. Any other name stops with an error. It sets the healthy runs and harmless changes the design asks for: five and ten on FastAPI, five and none on Booker, three and none on Fineract. It also sets the fault sets made here that must be in the study with their number of old catches: `mutants` 100 and `wrong_answers` 76 on FastAPI, `mutants` 100 on Booker, `mutants` 30 on Fineract. On Fineract a scored entry needs the same ruled ids in `mutants` as its evidence holds, or it stops with an error, and a study without `mutants` stops with an error once an entry is read by that reader. Fewer old catches within that list leave keeps and beats pending. On the other systems a missing or short set leaves keeps and beats pending. A study whose only entries are void attempts reads no score, so it needs no such set.
* `limits` may be left out. The kit limits of the system then apply: 13 test functions, 13 cases and 222 lines on FastAPI, 9, 9 and 125 on Booker, 8, 8 and 242 on Fineract, with lines of at most 140 characters everywhere. On Booker the tests that run count as cases. A study whose `limits` differ from the kit limits stops with an error, so it cannot waive them.
* The FastAPI design has exactly two fault sets made here. By Ruling 4 the K24 guard list is not one of them. A study that marks a set as made here which the design of its system does not name stops with an error. Mark such a set `public`: it is shown and never decides.
* `pool` lists the old tests that the best pick and the random picks both draw from. Without it the pool is every test that kills a fault. Give it when some old tests kill nothing, or the random picks look better than they are.
* `fault_sets` gives each set its kill table. `format` is `rows` for a JSON list or JSON lines with `id` and `killed_by` (or `killers`), or `csv` for rows of `fault`, `test` and `killed`. `only` names a file with the faults the design samples: a JSON list, a JSON object with the list under `sample` or `caught`, or text with one id per line. Add `"complete": false` when the kill table tried only some old tests per fault. Such a table cannot decide keeps or beats.
* `scores` lists score folders. `path` and `format` are required. `format` is `fastapi` (the `score.json` and
  `records.jsonl` of the K27 FastAPI scorer), `booker` (the `SUMMARY.json` and `mutants/` of the K27 Booker scorer)
  or `fineract` (a run folder of the K27 Fineract scorer, described below). Two entries whose paths lead to one
  folder, also through a link, stop with an error. The folder named in `path` must have the name of the folder it
  leads to, so a link under another name stops with an error, and the registry is looked up by that one name. A
  published score that names its run, as the `run` of a Booker or Fineract summary and the `name` of a FastAPI score
  do, must name the folder, or the study stops with an error. A Booker catch by a container
  timeout alone, with no failed test and no error, stays not measured. A score whose `format` is not the `system` of
  the study stops with an error before it is read. `kind` is `blind rewrite` (the default), `old suite`,
  `pasted suite`, `helpers only`, `random pick`, `reduce` or `earlier rewrite, not blind`.
  The fields of every score entry are checked when the study is read, before anything is built. A score entry knows
  `path`, `format`, `kind`, `model`, `run`, `void`, `note`, `saw`, `saw_note`, `inside_kit` and `inside_note`. Each
  of them except `run` is text with more than spaces in it. `format`, `kind`, `saw` and `inside_kit` must also be one
  of the values named here, and an audit answer is `yes` or `no`. `run` is a whole number above zero. No field may be null,
  an audit note needs its answer, and an entry without `path` or `format` stops with an error. Any other field, or a value that breaks these rules, stops with an error that
  names the entry and the field.
  `fineract` reads one run folder of the K27 Fineract scorer: its `fineract-summary.json` and the evidence folder
  that summary names. By Ruling 9 of K27 a catch is the loose count of the frozen design, and only the loose count
  of a scored suite decides. The best pick of old tests still comes from the strict catches of the old tests. A catch
  means a test failed or errored while the mutant was on, in the first pass or in the second look with all tests. A loose catch of the first pass
  stays a catch when the second look of that mutant misses it or ends in an error. The strict count, where that
  test also ran the changed place, is shown beside it, and the cell says when the two differ. A mutant whose last
  run ended in an error, a crash or an invalid mutant and that no pass caught stays not measured. The strict count
  reads only that last run, so its strict result is not known even when the first pass caught it loosely. The cell
  then says how many strict results are not known, and the strict range of the model reads `at least`.
  The checks depend on the state of the summary, and every field a check reads must be there with the right type.
  Every summary must name this run, have the state `scored`, `healthy failed` or `incomplete`, name an evidence
  folder of the run, and match the copy the scorer keeps in that folder. An `incomplete` attempt needs nothing more,
  so it may lack the size and the healthy logs. A `healthy failed` run also needs `size.txt` and all three healthy
  logs, which must agree with the state and the passed healthy runs of the summary. It has no kill table. A `scored`
  run needs `size.txt` and all three healthy logs too. Only a `scored` run is checked further: its mutants match the
  ruled list of the study, every kill line has the fields and a status the engine writes, the first pass holds each
  ruled mutant once, the second look holds each strict miss of the first pass once, and the strict and loose counts
  of the first pass and the final counts match the summary.
  Any difference stops with an error. A study without the fault set `mutants` stops too.
  The size is what the kit size script printed in `size.txt`. The verdict of that script is kept as evidence and
  decides nothing, since it also refuses things the size rule does not cover. The limits are judged on the counts.
  A run whose healthy runs failed keeps its size and healthy runs, has no mutant count and reads not valid.
  Only a run with no summary reads `pending: run not scored yet`. An attempt that ended without a score reads
  `pending: the scoring attempt ended without a score`. The table shows the latest summary. While a run is scored
  again the scorer keeps the earlier summary until the new one replaces it.
  The reader reads the 30 mutants only. When the null cases of the K26 guard pass, the scorer also writes guard
  results, and the reader ignores them. Read the guard before the table reports verdicts once that set counts.
  `note` marks a run a reader may want to leave out. It is shown like the note of the registry below.
  `void` gives the reason an attempt never counts, as for an attempt whose test bridge was broken (Ruling 11 of K27).
  Its row keeps the reason and reads `void` in all four verdicts. It is left out of the model rows and every pair.
  A void attempt is never a marked run, whatever note or audit answer it has.
  A void entry whose folder holds a published score stops with an error, so a scored run cannot be hidden.
  Only the format `fineract` takes `void`, because only there the run folder is the score folder. A `void` on a
  `booker` or `fastapi` entry stops with an error that says a void attempt is not supported for that format.
  `saw` and `inside_kit` give the two answers of a session audit (Ruling 2 of K27): whether the run saw faults,
  scores or earlier results, and whether it stayed inside the kit. Each is `yes` or `no`, with an optional
  `saw_note` or `inside_note`. Any other value stops with an error. When one entry has either answer, the table
  shows both as columns, a blind run without the answer reads `not reported`, and a run with `saw` `yes` counts as
  marked. A cell points to its note, and the notes follow the table. Without answers the table has no such columns.
* `registry` is the run registry of K27. It is the one source of who a run is. When the folder name of a score entry
  is a run in it, the run is a blind rewrite of the codebase its row gives. A row of another codebase than the
  `system` of the study stops with an error that names the entry. Otherwise the run is a blind rewrite and its model, run number and level come from its row. The entry may
  repeat `kind`, `model` and `run`, and a value that differs stops with an error that names the entry and the field.
  So a registered run cannot be listed as a control. When the registry has the run but its folder is missing, the
  study stops with an error that gives the path, also for a void entry. A run that waits for its score or is void
  may not be in the registry yet. Only then does its score entry give `model` and maybe `run`, and its level stays
  blank. Only the Fineract reader shows a run without a score as pending: such a planned run whose folder does not
  exist yet reads `pending: run not scored yet`. A `booker` or `fastapi` entry whose folder or score file is missing
  stops with an error that names the entry and the path, registered or not. Models are compared
  without regard to case and shown in lower case, so `Sol` and `sol` are one model. In a study with a registry, or with a `model` in any entry, a blind run with a model from
  neither, or a blank one in the registry, stops with an error that names it, so no listed run drops out of the
  totals. Once the registry has labelled the runs, a model with spaces around it stops with an error, and so do two
  blind runs that are not void with the same model and run number. Both errors name the runs. A study with neither shows its
  blind runs and their verdicts without a model, and its model part says so. A scored run that is not in the
  registry stops with an error. A run whose registry state is `collected-no-done` was collected at the limit after
  one pass (Ruling 7 of K27). Its level cell says so, and a line under the table names it. The per model table
  shows each model with a marked run twice: with all its runs and without its marked runs. The comparisons of two
  models use all runs but void ones, marked runs too.
* `model_notes` gives a sentence per model, such as that its runs are not fully independent (Ruling 8 of K27).
  The sentence is printed after every pair, also the pairs that do not name the model, so a quoted pair keeps it.
  A line break in a note is printed as a space, so the note stays in the line of the pair. A note on a model no
  blind run has stops with an error, and so do two notes on one model in another case.
* `selection` is a `selection.json` of `select`. Selected becomes Reduce and every baseline draw a random pick. The `groups` that `select --objective tests` writes work too. Its test ids must be in the pool.
