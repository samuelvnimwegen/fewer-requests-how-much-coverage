# lesstests

Start with the [pytest quick start](quick-start.md). It takes a small REST API suite from four tests to a checked list of three.

* [Record your own suite](any-suite.md) with `watch` and `join`, then choose tests with `reduce`.
* [Check the pick with `repair`](commands.md#repair) and see which dropped tests it needs.
* [Java suites and thesis subjects](setup.md) have a separate setup and workflow.

## Where to read more

| Page | What it explains |
|---|---|
| [How it works](how-it-works.md) | What every step does, and why it does it that way |
| [Java setup](setup.md) | What to install for each thesis subject |
| [Commands](commands.md) | Every command with its options |
| [Suites of any framework](any-suite.md) | The one file layout for a suite in any language, the items read from it, and `reduce` |
| [Output](output.md) | The files a run writes |
| [Boundary values](boundary.md) | Where the edges of a request value come from |

## Where the code is

Everything is in `src/lesstests`, with one folder per step. The tests in `tests/` use the same folders.

| Path | What it holds |
|---|---|
| `cli.py` | The command line, with one class per command |
| `http/exchange.py` | One request with its answer |
| `http/api.py` | The API description, and which operation a request belongs to |
| `http/limits.py` | The limits the API description gives to a parameter or a body field |
| `boundary/values.py` | Valid edges, off points and random values |
| `boundary/candidates.py` | Find request values that did not come from earlier answers |
| `boundary/runs.py` | Run one test with a plan and store the result |
| `boundary/study.py` | Try each value and check the combined plans |
| `boundary/report.py` | Report accepted values, coverage recovery and safety |
| `wire/plan.py` | The request changes for one test |
| `wire/rewrite.py` | Read and replace values of a request and translate answers |
| `wire/session.py` | Apply a plan and log the changes |
| `record/proxy.py` | The proxies between the tests and the API |
| `record/tls.py` | The certificates the intercepting proxy shows to the tests |
| `record/recording.py` | The Record step and the recording folder |
| `record/policies.py` | The reset policies that look at the traffic since the last reset |
| `rerun/run.py` | Runs a recording's tests again in an order under a reset policy, and times each reset |
| `rerun/order.py` | The order of the tests in a run, from the recording, a file or a seeded shuffle |
| `rerun/compare.py` | Compares two runs test by test |
| `subject/java.py` | The Java tests, the compiled copy of their project and the JVM that runs them |
| `subject/service.py` | The server under test: a container, a container with a database, or a live API |
| `subject/subjects.py` | PetStore, VAmPI, Restful Booker, Google Drive and Fineract |
| `coverage/restcov.py` | Black box coverage, measured by RESTCov |
| `coverage/values.py` | Parameter value coverage, the eighth criterion, counted by the tool |
| `coverage/traffic.py` | The traffic items: commands, modes, fields, readbacks and disagreements |
| `coverage/failures.py` | Why a red test failed, read from the TestNG or JUnit XML report of its run |
| `suite/layout.py` | The recording of a suite in any framework: its tests and every request with its owner |
| `suite/watch.py` | `watch` and `join`: the traffic of a whole suite run, joined with the times of its tests |
| `suite/plugin/` | The pytest plugin that writes those times |
| `suite/routes.py` | Route shapes learned from traffic, for a suite with no API description |
| `suite/items.py` | The items of every test, read from that recording alone |
| `suite/pick.py` | `reduce`: the smallest cover or a budget pick from that recording |
| `coverage/jacoco.py` | The JaCoCo agent in the server, its dumps and the counting |
| `coverage/code.py` | The code coverage of recordings, plans and benchmark runs |
| `select/selection.py` | The selectors: random, by coverage at a budget, and the smallest cover |
| `select/baselines.py` | The baselines: Random, Greedy and FAST++ |
| `select/tied.py` | The tied picks: other suites that are exactly as good as Selected |
| `select/named.py` | The regression suite and the smoke suite |
| `select/study.py` | Selected against the baselines on a recording, and the report |
| `select/removal.py` | Removal of whole tests under a request budget, scored by request cases |
| `cases/` | Request cases, where their values came from, and the cases one recording loses against another |
| `labels/labels.py` | The labels file: one hand label per test, and the distinct fault a test shows |
| `labels/study.py` | The labelled faults each saved version of a Select run keeps, and the report |
| `merge/merger.py` | The Merge step |
| `merge/study.py` | Runs Merge or Plan on a recording and writes the folder Bench reads |
| `bench/versions.py` | The versions of a suite: Original, Select, and Select + Merge |
| `bench/benchmark.py` | The benchmark and its report |
| `repair/loop.py` | The loop that adds dropped tests back until a red kept test is green |
| `repair/runner.py` | Runs a list with the suite's own runner and reads its JUnit report |
| `repair/study.py` | `repair`: the picked list alone, the loop and the check of the repaired list |
| `support/` | The Java helpers the tool compiles next to a project |

## Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run basedpyright
uv run pytest
```
