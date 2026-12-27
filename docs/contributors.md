# Where the code is

Everything is in `src/lesstests`, with one folder per step. The tests in `tests/` use the same folders.

| Path | What it holds |
|---|---|
| `cli.py` | The command line, with one class per command |
| `api_traffic/request_response.py` | One request with its answer |
| `api_traffic/api_specification.py` | The API description, and which operation a request belongs to |
| `api_traffic/parameter_constraints.py` | The limits the API description gives to a parameter or a body field |
| `boundary/values.py` | Valid edges, off points and random values |
| `boundary/candidates.py` | Find request values that did not come from earlier answers |
| `boundary/runs.py` | Run one test with a plan and store the result |
| `boundary/boundary_value_trials.py` | Try each value and check the combined plans |
| `boundary/report.py` | Report accepted values, coverage recovery and safety |
| `wire/plan.py` | The request changes for one test |
| `wire/rewrite.py` | Read and replace values of a request and translate answers |
| `wire/session.py` | Apply a plan and log the changes |
| `record/proxy.py` | The proxies between the tests and the API |
| `record/address.py` | The address of a proxy or an API |
| `record/log.py` | The log of every exchange and what it hides |
| `record/connection.py` | The connection to the API and how its answers are read |
| `record/server.py` | The server under every proxy, which ends open streams |
| `record/request.py` | Read one request of a test |
| `record/forwarding.py` | Pass a request on to the API and its answer back to the test |
| `record/loopback.py` | Forward to whatever port on this machine a request names |
| `record/tunnel.py` | Read the HTTPS requests inside a CONNECT tunnel, for `record` only |
| `record/tls.py` | The certificates the intercepting proxy shows to the tests |
| `record/test_recorder.py` | The Record step: every test alone, with its traffic |
| `record/recorded_test.py` | What one test did: its outcome and its exchanges |
| `record/recording_storage.py` | The recording folder with its records and facts |
| `record/recording_reset.py` | When the service is reset: before every test or every class |
| `record/restcov_logs.py` | The log files RESTCov reads |
| `record/policies.py` | The reset policies that look at the traffic since the last reset |
| `rerun/run.py` | Runs a recording's tests again in an order under a reset policy, and times each reset |
| `rerun/order.py` | The order of the tests in a run, from the recording, a file or a seeded shuffle |
| `rerun/compare.py` | Compares two runs test by test |
| `subject/java.py` | The Java tests, the compiled copy of their project and the JVM that runs them |
| `subject/service.py` | The server under test: a container, a container with a database, or a live API |
| `subject/subjects.py` | PetStore, VAmPI, Restful Booker, Google Drive and Fineract |
| `coverage/restcov.py` | Black box coverage, measured by RESTCov |
| `coverage/values.py` | Parameter value coverage, the eighth criterion, counted by the tool |
| `coverage/comparison.py` | The coverage of all saved traffic next to that of the tests with a verdict |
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
| `select/solver_constraints.py` | The constraints of the selection programs: coverage, budget and prerequisites |
| `select/solver_results.py` | A cover with its lower bound, and the errors for a timeout or a budget that is too small |
| `select/baselines.py` | The baselines: Random, Greedy and FAST++ |
| `select/tied.py` | The tied picks: other suites that are exactly as good as Selected |
| `select/named.py` | The regression suite and the smoke suite |
| `select/selection_comparison.py` | Selected against the baselines on a recording, and the report |
| `select/removal.py` | Removal of whole tests under a request budget, scored by request cases |
| `cases/` | Request cases, where their values came from, and the cases one recording loses against another |
| `labels/labels.py` | The labels file: one hand label per test, and the distinct fault a test shows |
| `labels/known_bug_retention.py` | The labelled faults each saved version of a Select run keeps, and the report |
| `merge/merger.py` | The Merge step |
| `merge/merge_and_plan.py` | Runs Merge or Plan on a recording and writes the folder Bench reads |
| `bench/versions.py` | The versions of a suite: Original, Select, and Select + Merge |
| `bench/benchmark.py` | The benchmark and its report |
| `repair/loop.py` | The loop that adds dropped tests back until a red kept test is green |
| `repair/runner.py` | Runs a list with the suite's own runner and reads its JUnit report |
| `repair/suite_repair.py` | `repair`: the picked list alone, the loop and the check of the repaired list |
| `support/` | The Java helpers the tool compiles next to a project |

## Checks

```bash
uv run ruff check src tests examples
uv run ruff format --check src tests examples
uv run basedpyright
uv run pytest
```
