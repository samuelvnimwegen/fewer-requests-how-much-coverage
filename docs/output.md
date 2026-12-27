# Output

Recordings hold full request and response bodies. Keep them out of this public repo.

## The recording folder

| Path | What it holds |
|---|---|
| `meta.json` | The subject, suite, image and start and end time |
| `tests/` | One JSON file per test with its outcome, run time and every exchange |
| `restcov-logs/` | The same exchanges as RESTCov log files, one folder per test |
| `testng/` | The report and console output per test, from TestNG or `LesstestsJUnit` |
| `coverage/coverage.json` | The coverage items of every test and of the whole suite, under RESTCov's seven criteria, with the documented total of each |
| `coverage/coverage-comparison.json` | Made by `coverage`. The tests, requests and items per criterion of all saved traffic (`observed`) and of the tests with a verdict (`eligible`), the tests without a verdict, the items only they reached and, with code coverage, the JaCoCo counts of both |
| `coverage/parameter-values.json` | Made by `coverage`. The parameter value items of every test, the documented total, the sha256 of the API description and the paths the counter could not split |
| `selection/logs/*.tar.gz` | One archive per checked suite with the exact request and response files RESTCov read. Extract it to get the suite folder and one folder per test. If the check or packing fails, the new files stay in the unpacked folder and any older archive stays in place. |
| `selection/report.md` | Items lost under each criterion per budget for Selected and each baseline, the regression and smoke suites and, with JaCoCo, the rank of Selected for lines, branches and methods against each baseline. When red tests alone reach RESTCov items or `--traffic` is set, a table counts the red tests and their unique items kept, and traffic items kept and lost per family. |
| `selection/selection.json` | Every smaller suite with its tests, items reached (`covered`) and lost (`lost`) per criterion and requests under `versions` (the tied picks as version `tied`), the regression and smoke suites under `named`, and the text FAST++ read under `fast_text` when FAST++ ran. `parameter_values` says whether Selected used parameter values. The full suite and each budget version have a `red` block for red tests and the RESTCov items only they reach, and a `traffic` block for any enabled families. |
| `known-bugs/report.md` | Distinct labelled faults and labelled tests kept per version, after `known-bugs` |
| `known-bugs/known-bugs.json` | The same counts for the full suite and for every saved version and draw, with the hash of the labels file |

With code coverage it also holds:

| Path | What it holds |
|---|---|
| `selection/code-lost.md` | The classes and methods each Selected version lost |
| `code-coverage/exec/` | One JaCoCo dump per test |
| `code-coverage/idle.exec` | What Fineract covered running alone, which every count leaves out |
| `code-coverage/classes/` | The server's class files, copied out of its image |
| `code-coverage/check.json` | The count of all dumps that JaCoCo's own report agreed with, and the classes that ran without a class file |
| `code-coverage/check-observed.json` | The same count with the dumps of tests without a verdict included, when there are any |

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

A family in the plan may have a `rule` key that limits it to one case. A family without that key covers every reply at its location, and a plan written before rules existed loads unchanged. Only a missing key means no rule. A rule that is empty, has two kinds or has an unknown kind stops the load. `fault-plan` draws no rules yet, so a rule is added to the plan file by hand.

| Rule in the plan | What it allows |
|---|---|
| `"rule": {"request": {"amount": 1000, "fixed": true}}` | Replies to requests whose JSON body has every one of these top level values |
| `"rule": {"true_value": "loan.active"}` | Replies in which the changed field has this value before the change |

| Path in the `fault-run --out` folder | What it holds |
|---|---|
| `kills.json` | The planned family count, receiver limit and one row per completed family. Each row gives the family with its rule, IDs of tests with confirmed catches, the verdict, `changed_answers` and the name of its evidence file. |
| `family-1.json`, `family-2.json`, … | A checkpoint for each family, keyed by test ID. Each pair includes its healthy control and, when run, the changed reply's edits, receipt, outcome and any repeat. |
| `identity.json` | The fingerprint used to check whether the run can resume |

A pair marked **not applied** had no usable healthy control or no confirmed delivery of the changed reply in the test method. **Unresolved** means the available evidence can't decide the result, for example when a catch doesn't repeat. A family with no confirmed catch is unresolved if all controls were excluded or any remaining pair lacks a clear pass.

`changed_answers` counts the sampled tests in whose first fault run the proxy changed a reply and wrote it to the client in full. It does not ask for a receipt from the test, so a pair can count here and still be **not applied**. The repeat runs that confirm a catch are not counted. The proxy changes one reply per run, so the count is at most the number of sampled tests. A test whose healthy control was excluded has no fault run and adds nothing. A count of 0 means the proxy sent no changed reply for this family, for example because its rule fitted no reply on this run or no sampled test called the operation. Such a family is unresolved and says nothing about what the tests check.

**Not caught by the sampled tests** means at least one usable pair received the change and every pair left after control exclusions passed. Excluded and untried receivers are still unknown.

## The frame file

Every exchange that `record` stores has `sent_ns`, the wall clock time in nanoseconds the proxy got the request. A frame file says when each test body and hook ran on the same clock. It holds one JSON object per line, one line per finished frame.

| Field | What it holds |
|---|---|
| `kind` | `body`, `before-test`, `after-test`, or `shared` for a class or module fixture |
| `hook` | The hook or fixture, such as `pkg.Ext#beforeEach`, and empty for a body |
| `test` | The test id, and empty for a shared fixture |
| `group` | The test class or module |
| `start_ns` and `end_ns` | When the frame started and ended |
| `thread` | The thread it ran on, which may be left out |

Every field but `thread` must be there, the times as whole numbers and the rest as text. The reader stops at the first line that breaks this and names it.

`hooks --out` writes one JSON object.

| Key | What it holds |
|---|---|
| `requests` | All requests of the recording |
| `near_edge` and `margin_ms` | The requests within `margin_ms` of any frame edge |
| `places` | The requests per place, `outside` included |
| `hook_share` | The part of all requests that hooks around a test sent, as a fraction between 0 and 1 |
| `hooks` | One row per hook of each class or module with its `kind`, `group`, `hook`, `calls` and `requests` |
| `candidates` | The rows of `hooks` around a test with at least one request |

A fixture that sets up and tears down counts two calls.

## The boundary folder

Keep the output and store private. They can contain headers, request bodies and test output.
Use a dedicated folder. Repeating the report replaces its coverage logs and reports.

| Path | What it holds |
|---|---|
| `report.md` | Values tried and kept, skip reasons, cost, safety, coverage and findings |
| `boundary.json` | The counts, reasons by candidate under `skipped`, plans and trials |
| `runs/` | Stored runs and the recording digest, unless `--store` points elsewhere |
| `reports/` | Framework output from the last live run per test |
| `logs/`, `restcov/` | Traffic logs and RESTCov reports for final runs and accepted trials |
| `.boundary-files.json` | Paths used to guard against mixing coverage logs from different commands |
