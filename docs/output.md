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

## Response fault measurements

`faults --out` writes a JSON array with the family and receiver IDs in each row. `fault-plan --out` writes the ordered schedule plus counts and time estimates for the full plan and its first 20 families.

A plan drawn without `--cases` has none of these fields and keeps the format it had before. A family in the plan may have a `rule` key that limits it to one case. A family without that key covers every reply at its location, and a plan written before rules existed loads unchanged. Only a missing key means no rule. A rule that is empty, has two kinds or has an unknown kind stops the load. `fault-plan --cases` draws rules, and a rule can also be added to the plan file by hand.

The report of the plan has a `case_families` block. `asked` is the number that `--cases` asked for and `missing` is how many of them the draw could not find. `sampled` is the number of families with a rule in the reported part of the plan and `drawn` splits those by kind of rule, so both count the first 20 families only in `first_20`. `rejected` counts the families that a check turned down before enough were found, where one case may try several fields and changes: `no narrowing`, `not stable` and `no passing receiver`. `stability_checked_against` lists the other healthy recordings.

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
