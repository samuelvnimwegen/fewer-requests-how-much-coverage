# lesstests

`lesstests` records a REST API test suite through a proxy and cuts it down by black box coverage. On a server it runs itself, it can also measure how much of the server's code the smaller suites still reach.

It covers the Record and Select steps of the scope, plus a Merge step and a benchmark. It runs on the PetStore, VAmPI, Restful Booker and Google Drive suites of Besjes et al. and on the integration tests of Apache Fineract.

## The steps

```mermaid
flowchart LR
    suite[Test suite] --> record[Record]
    record --> coverage[Coverage]
    coverage --> select[Select]
    select --> known[Known bugs]
    coverage --> merge[Merge]
    coverage --> plan[Plan]
    merge --> bench[Bench]
    plan --> bench
```

| Step | Command | What it does | Code |
|---|---|---|---|
| Record | `lesstests record` | Runs every test alone through a proxy and stores each request and answer. | `record/`, `subject/` |
| Coverage | `lesstests coverage` | Measures every test and the whole suite with RESTCov. | `coverage/` |
| Select | `lesstests select` | Builds smaller suites by coverage and compares them with random ones, and on request with Greedy and FAST++ ones and with other picks that are exactly as good. | `select/` |
| Known bugs | `lesstests known-bugs` | Counts the hand labelled faults each smaller suite of Select keeps. | `labels/` |
| Merge | `lesstests merge` | Joins tests that hit the same operation and status into one test. | `merge/` |
| Plan | `lesstests plan` | Plans Original and Select for a suite that Merge can't rewrite. | `merge/study.py` |
| Bench | `lesstests bench` | Runs every version as one whole suite and times it. | `bench/` |

`record --code-coverage` adds server code coverage with JaCoCo to every step after it.

## Where to read more

| Page | What it explains |
|---|---|
| [How it works](how-it-works.md) | What every step does, and why it does it that way |
| [Setup](setup.md) | What to install, and what each API needs before a run |
| [Commands](commands.md) | Every command with its options |
| [Suites of any framework](any-suite.md) | The one file layout for a suite in any language, the items read from it, and `reduce` |
| [Output](output.md) | The files a run writes |

## Where the code is

Everything is in `src/lesstests`, with one folder per step. The tests in `tests/` use the same folders.

| Path | What it holds |
|---|---|
| `cli.py` | The command line, with one class per command |
| `http/exchange.py` | One request with its answer |
| `http/api.py` | The API description, and which operation a request belongs to |
| `record/proxy.py` | The proxies between the tests and the API |
| `record/tls.py` | The certificates the intercepting proxy shows to the tests |
| `record/recording.py` | The Record step and the recording folder |
| `subject/java.py` | The Java tests, the compiled copy of their project and the JVM that runs them |
| `subject/service.py` | The server under test: a container, a container with a database, or a live API |
| `subject/subjects.py` | PetStore, VAmPI, Restful Booker, Google Drive and Fineract |
| `coverage/restcov.py` | Black box coverage, measured by RESTCov |
| `coverage/values.py` | Parameter value coverage, the eighth criterion, counted by the tool |
| `coverage/traffic.py` | The traffic items: commands, modes, fields and readbacks |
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
