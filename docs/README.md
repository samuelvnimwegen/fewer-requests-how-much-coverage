# lesstests

`lesstests` records a REST API test suite through a proxy and cuts it down by black box coverage. On a server it runs itself, it can also measure how much of the server's code the smaller suites still reach.

It covers the Record and Select steps of the scope, plus a Merge step and a benchmark. It runs on the PetStore and Google Drive suites of Besjes et al. and on the integration tests of Apache Fineract.

## The steps

```mermaid
flowchart LR
    suite[Test suite] --> record[Record]
    record --> coverage[Coverage]
    coverage --> select[Select]
    coverage --> merge[Merge]
    coverage --> plan[Plan]
    merge --> bench[Bench]
    plan --> bench
```

| Step | Command | What it does | Code |
|---|---|---|---|
| Record | `lesstests record` | Runs every test alone through a proxy and stores each request and answer. | `record/`, `subject/` |
| Coverage | `lesstests coverage` | Measures every test and the whole suite with RESTCov. | `coverage/` |
| Select | `lesstests select` | Builds smaller suites by coverage and compares them with random ones. | `select/` |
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
| [Output](output.md) | The files a run writes |
| [Results: the blind rewrite arm](results/README.md) | Blind rewrites by five models against picks of old tests, on three applications |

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
| `subject/subjects.py` | PetStore, Google Drive and Fineract |
| `coverage/restcov.py` | Black box coverage, measured by RESTCov |
| `coverage/traffic.py` | The traffic items: commands, modes, fields and readbacks |
| `coverage/jacoco.py` | The JaCoCo agent in the server, its dumps and the counting |
| `coverage/code.py` | The code coverage of recordings, plans and benchmark runs |
| `select/selection.py` | The selectors: random, by coverage at a budget, and the smallest cover |
| `select/study.py` | Selected against Random on a recording, and the report |
| `merge/merger.py` | The Merge step |
| `merge/study.py` | Runs Merge or Plan on a recording and writes the folder Bench reads |
| `bench/versions.py` | The versions of a suite: Original, Select, and Select + Merge |
| `bench/benchmark.py` | The benchmark and its report |
| `arms/handin.py` | A suite handed in from outside the tool, such as a blind rewrite, its manifest and its size limits |
| `arms/scoring.py` | One score for every arm, the kill tables, the best and random picks, and the live runner seam |
| `arms/outside.py` | Readers for the scores of the K27 FastAPI and Booker scorers and for the run registry |
| `arms/verdict.py` | Yes, no or pending with a reason |
| `arms/reading.py` | The reading rule: valid, keeps, beats a pick, per model and between models |
| `arms/table.py` | The table with the blind rewrite rows next to the other arms |
| `arms/study.py` | The study file that `arm-table` reads |
| `support/` | The Java helpers the tool compiles next to a project |

## Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run basedpyright
uv run pytest
```
