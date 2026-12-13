# lesstests

`lesstests` records a REST API test suite through a proxy and cuts it down by black box coverage. On a server it runs itself, it can also measure how much of the server's code the smaller suites still reach.

It covers the Record and Select steps of the scope, plus a Merge step and a benchmark. It runs on the PetStore, VAmPI, Restful Booker and Google Drive suites of Besjes et al. and on the integration tests of Apache Fineract.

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
| Boundary values | `lesstests boundary` | Swaps made up request values of kept tests for edges of the API description and keeps the ones the tests accept. | `boundary/`, `wire/` |

`record --code-coverage` adds server code coverage with JaCoCo to every step after it.

## Where to read more

| Page | What it explains |
|---|---|
| [How it works](how-it-works.md) | What every step does, and why it does it that way |
| [Setup](setup.md) | What to install, and what each API needs before a run |
| [Commands](commands.md) | Every command with its options |
| [Output](output.md) | The files a run writes |
| [Boundary values](boundary.md) | Where the edges of a request value come from, how the proxy changes a request in flight, and what the `boundary` command does |

## Where the code is

Everything is in `src/lesstests`, with one folder per step. The tests in `tests/` use the same folders.

| Path | What it holds |
|---|---|
| `cli.py` | The command line, with one class per command |
| `http/exchange.py` | One request with its answer |
| `http/api.py` | The API description, and which operation a request belongs to |
| `http/limits.py` | The limits the API description gives to a parameter or a body field |
| `record/proxy.py` | The proxies between the tests and the API |
| `record/tls.py` | The certificates the intercepting proxy shows to the tests |
| `record/recording.py` | The Record step and the recording folder |
| `subject/java.py` | The Java tests, the compiled copy of their project and the JVM that runs them |
| `subject/service.py` | The server under test: a container, a container with a database, or a live API |
| `subject/subjects.py` | PetStore, VAmPI, Restful Booker, Google Drive and Fineract |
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
| `boundary/values.py` | The edges, off points and random valid values of one request value |
| `boundary/candidates.py` | The candidate values of a recorded test |
| `boundary/runs.py` | One test alone under a plan, and the folder that keeps every such run |
| `boundary/study.py` | The Boundary values step with its keep rule |
| `boundary/report.py` | Values kept, cost, safety, coverage recovered and findings |
| `wire/plan.py` | The plan of one test run: values to replace and requests to add |
| `wire/rewrite.py` | Reads and replaces single values of a request, and translates answers back |
| `wire/session.py` | Applies a plan inside the proxy and logs what it changed |
| `support/` | The Java helpers the tool compiles next to a project |

## Checks

```bash
uv run ruff check src tests
uv run ruff format --check src tests
uv run basedpyright
uv run pytest
```
