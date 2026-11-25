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

## The plan folder

The plan folder holds `meta.json`, which names the recording's project copy for the benchmark, `plan.json`, `plan.md` and `bench/`.
