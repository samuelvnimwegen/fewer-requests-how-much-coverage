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

| Path in the `fault-run --out` folder | What it holds |
|---|---|
| `kills.json` | The planned family count, receiver limit and one row per completed family. Each row gives the family, IDs of tests with confirmed catches, the verdict and the name of its evidence file. |
| `family-1.json`, `family-2.json`, … | A checkpoint for each family, keyed by test ID. Each pair includes its healthy control and, when run, the changed reply's edits, receipt, outcome and any repeat. |
| `identity.json` | The fingerprint used to check whether the run can resume |

A pair marked **not applied** had no usable healthy control or no confirmed delivery of the changed reply in the test method. **Unresolved** means the available evidence can't decide the result, for example when a catch doesn't repeat. A family with no confirmed catch is unresolved if all controls were excluded or any remaining pair lacks a clear pass.

**Not caught by the sampled tests** means at least one usable pair received the change and every pair left after control exclusions passed. Excluded and untried receivers are still unknown.

## Arm table

`arm-table` writes one Markdown file per system. The first table has one row per arm: the controls, Reduce and the
blind rewrite runs. Each fault set column counts the faults the old suite also catches, with the faults not measured
in brackets. The last four columns read the design's rule.

The Level column holds the level of a blind run. A note on an arm, such as a run collected at the limit after one
pass, follows its level, and a line under the table names every marked arm. A run that saw something is marked too.
Its answer and the reference to its note are in the Saw column, and the note itself is under the table. A void
attempt is never marked, whatever note it carries. The per model
table shows a model with a marked blind run twice: with all its runs and again without its marked runs. A noted
control never enters a model row, so it gets no such row. The comparisons of two models use all runs but void ones.
A void attempt keeps its row with its reason after its level, blank numbers and `void` in all four verdicts. A line
under the table names it, and it is left out of the model rows, the Runs count and every pair. A fault set
with a strict count, as on Fineract, shows it beside the loose count in brackets and says when the two counts differ.
A strict count with faults whose strict result is not known says how many, as in `strict 29 with 1 not measured`.
The model rows show the strict range beside the loose range in the same way. Only the loose count of a scored suite
decides. The best pick of old tests still comes from the strict catches of the old tests.
Two short lines under the table explain it. The first says that Kind names the arm a run was set up as and that Level
says how it was set up. Could not means the
maker ran as its own Unix user, set up to keep it away from the files of the study. When the table has audit columns
the line adds that how well that held for a run is in those columns and their notes. Did not means it ran as the
main user. A blank level means the study gives no registry level for that blind run. With audit columns the line
ends with what they mean, as given below. The first line is there when a run has a level or an audit answer, or a blind run has no level.
The second, only on a system with a strict count, says what the loose and the strict count are, that only the loose count of a scored suite decides and that the best pick of old tests comes from their strict catches.

In the per model table Runs counts every run of the model, scored or not. When the study has a void attempt, the
first sentence says that Runs leaves void runs out, and the next says why. When every blind run is void, the model
part says that no blind run counts. A range covers the runs with a count on
that fault set and says how many they are when they are fewer, as in `30, 30, 30 over 1 of 3 runs`. The strict
range covers the same runs as the range beside it, unless it states its own runs because fewer runs have a strict count. A range with a run that has faults not measured holds only
the catches seen, so it reads `at least` and says how many such runs it holds. The same holds for a strict range
with a run whose strict result is not known for some fault. The spread of a model in a pair is known only when
every run of the model was fully measured on that set and its kill table is not sampled. The sentences on strict
ranges, on lower bounds and on unknown spreads are shown only where such a range or spread is. A pair that
waits for evidence reads pending with its reason. When every pending pair waits for the same reason, a line above the
pairs gives it once, also when other pairs decided.

When the study gives session audits, two columns follow the level: "Saw faults, scores or earlier results" and
"Stayed inside the kit". A cell reads yes, no or `not reported`, with a reference such as "(note 3)" when the run
has a note for that column. The notes follow the table once as a numbered list in the order of the rows. Each starts
with the run and the column. A control without an answer has a blank cell. Kind stays `blind rewrite` for every run
of the blind arm, also when its audit says yes under Saw.

Both answers come from an auditor of another model who read the session record of the run, so they say what the
record shows, not what happened outside it (Ruling 2 of K27). Saw faults, scores or earlier results is yes when the
record shows that a fault list, a score or a result of another run reached the maker while it could still change its
suite. Where the record cannot tell, that column gives yes. Stayed inside the kit is no when the record shows that the
maker got something back from outside its kit and its own home: a reply about a file or folder of the experiment or of
another user, also a listing or the details of a file such as its mode, owner, size or date without its text, another
user's process information, or an answer from the network (Ruling 10). An attempt that was refused, ordinary tool
output that gives no such information, the maker's own scratch files and what the harness itself puts in front of a maker do not make a no. Where the
record cannot tell whether something came back, the column gives no. The legend under the table says the same.

When all four verdicts of a row wait for the same reason, the first verdict names it and the others read pending.

* **Valid**: inside the limits, passes every healthy run the design asks for, and gives at most 2 false alarms where harmless changes exist. By Ruling 1 a control is not held to the limits, and a note under the table says so.
* **Keeps**: valid, and on every fault set made here catches at least 95 of every 100 faults the old suite catches.
* **Beats a pick of its size**: valid, and on every fault set made here catches more than the best pick of as many old tests as the run has test functions (Ruling 3). A tie is a no. A control larger than the limit is compared with a pick of its own size, so the old suite can never beat a pick.
* **Beats the pick of the limit**: the same check against the best pick at the size limit, shown next to it. For a suite at or below the limit this bar is at least as hard. For a control larger than the limit it can be easier, as for the old Booker suite of 33 tests, which reads no at its own size and yes at the limit of 9. The verdict that counts is the one at the suite's own size.

A verdict reads **pending** with its reason when what was measured cannot decide it, unless the row gives a shared
reason once as above. That happens when only some healthy runs were measured, when the number of harmless changes
measured is not the number the design has, when faults were not measured and could still change the answer, when a kill
table that decides the verdict is sampled, or when a fault set the design requires is missing from the study or holds
fewer old catches than the design gives. A Fineract study without the set `mutants` stops with an error as soon as it
has an entry its reader reads. Only the Fineract reader shows a run without a score as pending. A Booker or FastAPI
entry whose score is missing stops with an error that names the entry and the path. More than 2 false alarms is a no even before every harmless change is measured.
Missing evidence never reads as yes. On FastAPI the note under the table also names Ruling 4: the K24 guard list is not
a fault set of K27, so only the mutants and the wrong answers decide.

A sampled kill table may miss old catches, so its column heading in both tables reads `at least`.

Then come the best and random picks at the size limit, both marked `at least` for a sampled kill table, with the random quartiles taken inside the range the draws found, one row per model with its counts and its lowest, middle and highest catches per fault set, and every pair of models with the rule's verdict and the spread of each model.
