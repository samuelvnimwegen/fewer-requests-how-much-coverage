# Output

Recordings hold full request and response bodies. Keep them out of this public repo.

## The recording folder

| Path | What it holds |
|---|---|
| `meta.json` | The subject, suite, image and start and end time |
| `tests/` | One JSON file per test with its outcome, run time and every exchange |
| `restcov-logs/` | The same exchanges as RESTCov log files, one folder per test |
| `testng/` | The report and console output per test, from TestNG or `LesstestsJUnit` |
| `coverage/coverage.json` | The coverage items of every test and of the whole suite |
| `selection/report.md` | RESTCov items lost per budget and, with JaCoCo, the rank of Selected for lines, branches and methods against each baseline |
| `selection/selection.json` | Every smaller suite with its tests, items and requests |

With code coverage it also holds:

| Path | What it holds |
|---|---|
| `selection/code-lost.md` | The classes and methods each Selected version lost |
| `code-coverage/exec/` | One JaCoCo dump per test |
| `code-coverage/idle.exec` | What Fineract covered running alone, which every count leaves out |
| `code-coverage/classes/` | The server's class files, copied out of its image |
| `code-coverage/check.json` | The count of all dumps that JaCoCo's own report agreed with, and the classes that ran without a class file |

## The merge folder

| Path | What it holds |
|---|---|
| `merges.json` | Every merge tried, why it stayed or went, and every one-request test it couldn't merge with the reason |
| `rounds/` | Each round's sources, project copy and recording |
| `project/` | The copy with every kept merge, which the benchmark runs |
| `merged/` | The recording and coverage of the kept merges |
| `plan.json` and `plan.md` | The three versions and what the recordings predict |
| `bench/` | Every run with its logs, RESTCov report, TestNG output and JaCoCo dump, plus `report.md` and, with code coverage, `code-coverage.json` |

With code coverage, `rounds/` also holds a dump per merged copy, and `merged/` the dumps of the kept ones.

## The rerun folder

`rerun --out` writes a folder in the layout of a recording: `meta.json`, `tests/`, `restcov-logs/` and `testng/`, but no `project/`. Its `meta.json` also names the recording it ran from, the copy it ran and the policy under `policy`. Every policy but `every-test` also writes a name in words under `reset`, such as `after writes`, as `record` does. With `--write`, the named requests stand under `reset_writes`. `tool_commit` holds the git commit of the `lesstests` code that made the run. When that code is not in a git checkout, or git is missing, it says `unknown, the tool does not run from a git checkout`.

| Path | What it holds |
|---|---|
| `order.txt` | The tests in the order they ran, one id per line |
| `run.json` | The policy, the number of tests and resets, the wall time of the whole run with the start and the stop of the service, the time of each reset with the test it came before, the time of each test in run order, and under `after-difference` the first outcome, time and number of requests of each test that ran twice. Times are in seconds. |

`compare --out` writes `counts`, one entry per test that differs with its outcomes, calls and fields, the tests that differ only in the body of a server error under `error_bodies` in the same form, the tests only one run has, and the noise it left out.

## The plan folder

The plan folder holds `meta.json`, which names the recording's project copy for the benchmark, `plan.json`, `plan.md` and `bench/`.

## Response fault measurements

`faults --out` writes a JSON array with the family and receiver IDs in each row. `fault-plan --out` writes the ordered schedule plus counts and time estimates for the full plan and its first 20 families.

| Path in the `fault-run --out` folder | What it holds |
|---|---|
| `kills.json` | The planned family count, receiver limit and one row per completed family. Each row gives the family, IDs of tests with confirmed catches, the verdict and the name of its evidence file. |
| `family-1.json`, `family-2.json`, … | A checkpoint for each family, keyed by test ID. Each pair includes its healthy control and, when run, the changed reply's edits, receipt, outcome and any repeat. |
| `identity.json` | The fingerprint used to check whether the run can resume |

A pair marked **not applied** had no usable healthy control or no confirmed delivery of the changed reply in the test method. **Unresolved** means the available evidence can't decide the result, for example when a catch doesn't repeat. A family with no confirmed catch is unresolved if all controls were excluded or any remaining pair lacks a clear pass.

**Not caught by the sampled tests** means at least one usable pair received the change and every pair left after control exclusions passed. Excluded and untried receivers are still unknown.
