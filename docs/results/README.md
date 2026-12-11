# Results: the blind rewrite arm

A blind rewrite is a smaller test suite that a model writes from the source of an application and its old tests. Each maker received the application source, the old tests, a size limit and scripts to run and count its tests. The kit supplied no fault list, score or earlier result. Two makers later read an earlier result. This page compares blind rewrites with picks of old tests on three applications. The numbers come from experiment K27 of 11 December 2026. The suites were written and scored outside this tool. `lesstests arm-table` read the scores and applied the reading rule of the experiment.

## The three tables

| Application | Old suite | Limit for a new suite | Table |
|---|---|---|---|
| Restful Booker (small) | 33 tests, 497 lines | 9 tests, 125 lines | [Booker](blind-rewrite-arm-booker.md) |
| FastAPI template (medium) | 55 tests | 13 tests, 222 lines | [FastAPI](blind-rewrite-arm-fastapi.md) |
| Fineract (big), one test class | 16 tests, 485 lines | 8 tests, 242 lines | [Fineract](blind-rewrite-arm-fineract.md) |

The same limit applies separately to test functions and test cases. Each line may have at most 140 characters.

Five models took part: Astra, Fable, Neon, Opus and Sol. Each model has three scores per application, 45 in all. On Fineract a broken test runner forced a fourth Neon attempt. Two Neon suites were collected at the time limit. Each had passed once during development. The table also gives Neon's result with those two runs left out.

## What the tables say

Counts are faults that the old suite catches. The summary shows picks at the size limit. Each best count is the largest union of faults caught by that many old tests on that set. Each rewrite also has a verdict at its own number of test functions.

| Fault set | Blind rewrites, lowest and highest run | Best possible pick of old tests | Random pick, median of 1,000 draws in the arm table |
|---|---|---|---|
| Booker, mutants of 100 | 100 to 100 | 91 | 68 |
| FastAPI, mutants of 100 | 99 to 100 | 80 | 48 |
| FastAPI, wrong answers of 76 | 72 to 76 | 46 | 20 |
| FastAPI, public faults of 101 | 100 to 101 | 48 | 27 |
| Fineract class, mutants of 30 | 29 to 30 | 30 | 25 |

* On Booker and FastAPI every blind rewrite catches more than the best possible pick of its size.
* On Fineract the best pick of eight old tests covers all 30 mutants in the kill table. Eleven rewrites tied it. Four caught 29. None beat the best pick at its own size.
* On the sets used for the main verdict, 44 of 45 scored runs caught at least 95 percent on each set. One FastAPI run of Neon has 72 of 76 wrong answers and needs 73. The public FastAPI faults are shown for comparison.
* The main rule found no model difference on Booker or FastAPI. On Fineract every run of Opus, Fable and Sol catches 30 and every run of Astra 29. One mutant accounts for the gap. Nine of its eleven catches had a failure message consistent with inherited loan cleanup. The other two showed a failed check on the principal due.
* A separate Booker set contained mutants the old suite missed. Neon had more failures there than the other models. Stricter checks can also cause such failures.

What counts as a catch differs per application. On FastAPI, 234 of the 4,120 catches showed only a setup error. On Fineract a failure or error counts for a rewrite. The old pick also needs evidence that the failing test reached the changed code. Both counts agree for every scored rewrite here. The FastAPI scorer used a different draw sequence for its random picks. Its median on the public faults was 26. The arm table gives 27.

## How blind a run was

Each table has two columns per run, filled by an auditor of another model who read the session record.

* Astra, Fable, Opus and Sol ran as their own Unix user, set up to keep them away from the files of the experiment. Neon ran as the main user, so only its session record shows what it read.
* The auditors read 46 sessions, the 45 scored runs and the one attempt that could not be scored. The records show that two runs read an earlier result: two Fable runs on Fineract read a log that the first Fable run had left in a shared temporary folder. The log held a pass line and three run times. Both runs are marked, and the table also shows Fable's row without them.
* Thirteen sessions received information from outside their kits and homes. One more record was unclear and the table counts it as outside. On FastAPI a process listing showed one Fable maker a fault identifier. The auditor found no fault list or score in it.
* No audit can see what a model knows from training.

## The picking rule of `select` on the same faults

The rule of `select` was counted offline on the same kill tables: at a fixed size it keeps the tests that reach the most RESTCov items and then sends the fewest requests. The last column uses the optional cover budget. It asks for the fewest tests that still reach all the items reached by the old suite. The ranges cover all picks tied under the selection rule for the recorded trace. Fineract has just one best choice at each size.

| Fault set | At the size limit | With the cover budget |
|---|---|---|
| Booker, mutants of 100 | 9 tests: 53 to 66 | 8 tests: 51 to 68 |
| FastAPI, mutants of 100 | 13 tests: 63 to 67 | 32 tests: 86 to 94 |
| FastAPI, wrong answers of 76 | 13 tests: 18 to 25 | 32 tests: 61 to 63 |
| FastAPI, public faults of 101 | 13 tests: 31 to 34 | 32 tests: 74 to 78 |
| Fineract class, mutants of 30 | 8 tests: 24 | 3 tests: 15 |

These numbers are not rows in the three tables. Each arm row scores one suite, and these ranges cover several picks. The tool records only Java suites, so for Booker and FastAPI the rule ran on an older trace of the whole suite that was translated by hand. The Booker ranges use guessed response types. Other choices gave 53 to 68 at nine tests and 51 to 70 at eight. On FastAPI the 13 test pick changed when setup logins were left out. The traces follow full suite order. The selected Booker and FastAPI suites each include a test that fails alone. None of the selected suites was run to check its count or whether it passed on the healthy application.

## Limits

* The fault sets shown above hold only faults that the old suite catches. A rewrite can keep all of them and still have lost checks that no fault here measures. In the Fineract class all 15 rewrites combined several old checks on one loan. A high score cannot show whether every old check or separate starting state survived.
* One class stands for Fineract. The whole Fineract suite was not rewritten.
* The Fineract table uses the script's case count. Manual review gives one Opus suite eight cases where the script gives six. It still fits. Six suites would exceed eight if repeated loan workflows written out in the test counted as separate cases.
* In a Booker follow up, 13 of 15 suites rejected at least one of 16 changes the old suite accepted. Just three changes drew those alarms. The changes were chosen after the extra mutant results were known. This follow up gives no general false alarm rate. Fineract had no harmless change check.
* Each application had one size limit. The comparison cannot show how the models would do at another limit, or how small a blind rewrite can get.
* Three runs per model. The rule separates two models only if every run of one scores higher than every run of the other on every deciding set.
* The picks of old tests are counted from kill tables. Booker ran one random pick. It caught the same 63 mutants as its kill table predicted. FastAPI also ran one. It caught 45 mutants against a prediction of 50. Its 20 wrong answers and 22 public faults matched the predictions.
* Some planned FastAPI checks finished after blind scoring began. Fineract has no record of a full check of the verdict rule before blind scoring. Its best pick on the 30 mutants comes from the earlier kill table.

## Making the tables again

Each table comes from a study file that names the kill tables, the score folders and the run registry:

```bash
uv run lesstests arm-table arm-study.json --out ARM-TABLE.md
```

The study files and the scores are in the private notes of the experiment, not in this repository. [Commands](../commands.md) describes the study file and [Output](../output.md) the table.
