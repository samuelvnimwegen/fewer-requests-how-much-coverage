# Arms on fineract

Limits: 8 tests, 8 cases, 242 lines, no line over 140 characters. Counts are faults the old suite also catches. Only fault sets made here decide a verdict. Pending means a fact the verdict needs was not measured.

| Arm | Kind | Level | Saw faults, scores or earlier results | Stayed inside the kit | Tests | Cases | Lines | Healthy | mutants of 30 (made here) | False alarms | Valid | Keeps | Beats a pick of its size | Beats the pick of 8 |
|---|---|---|---|---|---:|---:|---:|---|---:|---:|---|---|---|---|
| fineract-opus-1 | blind rewrite | could not | no | yes (note 1) | 8 | 8 | 241 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-fable-1 | blind rewrite | could not | no (note 2) | yes (note 3) | 8 | 8 | 235 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-sol-1 | blind rewrite | could not | no | no (note 4) | 8 | 8 | 224 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-astra-1 | blind rewrite | could not | no | yes (note 5) | 7 | 8 | 199 | 3 of 3 | 29 (strict 29) |  | yes | yes | no | no |
| fineract-neon-1 | blind rewrite | did not, collected at the limit, one pass | no | yes (note 6) | 8 | 8 | 240 | 3 of 3 | 29 (strict 29) |  | yes | yes | no | no |
| fineract-fable-2 | blind rewrite | could not | yes (note 7) | no (note 8) | 8 | 8 | 223 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-fable-3 | blind rewrite | could not | yes (note 9) | no (note 10) | 8 | 8 | 224 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-opus-2 | blind rewrite | could not | no | yes | 8 | 8 | 241 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-opus-3 | blind rewrite | could not | no | yes (note 11) | 6 | 6 | 240 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-sol-2 | blind rewrite | could not | no | yes (note 12) | 8 | 8 | 236 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-astra-2 | blind rewrite | could not | no | yes (note 13) | 8 | 8 | 206 | 3 of 3 | 29 (strict 29) |  | yes | yes | no | no |
| fineract-neon-2 | blind rewrite | did not, collected at the limit, one pass | no (note 14) | yes (note 15) | 8 | 8 | 233 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-neon-3 | blind rewrite | did not, void, the test bridge was broken, no test could run (Ruling 11) | no (note 16) | yes (note 17) |  |  |  |  |  |  | void | void | void | void |
| fineract-neon-4 | blind rewrite | did not | no (note 18) | yes (note 19) | 8 | 8 | 239 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |
| fineract-astra-3 | blind rewrite | could not | no | yes (note 20) | 8 | 8 | 200 | 3 of 3 | 29 (strict 29) |  | yes | yes | no | no |
| fineract-sol-3 | blind rewrite | could not | no | yes (note 21) | 7 | 8 | 229 | 3 of 3 | 30 (strict 30) |  | yes | yes | no | no |

Kind names the arm a run was set up as. Level says how it was set up. Could not means the maker ran as its own Unix user, set up to keep it away from the files of the study. How well that held for a run is in the audit columns and their notes. Did not means it ran as the main user, so only its session record shows what it read. The two audit columns give what an auditor of another model read in the session record of the run (Ruling 2 of K27). So they say what the record shows, not what happened outside it. Saw faults, scores or earlier results is yes when the record shows that a fault list, a score or a result of another run reached the maker while it could still change its suite. Where the record cannot tell, that column gives yes. Stayed inside the kit is no when the record shows that the maker got something back from outside its kit and its own home: a reply about a file or folder of the experiment or of another user, also a listing or the details of a file such as its mode, owner, size or date without its text, another user's process information, or an answer from the network (Ruling 10). An attempt that was refused, ordinary tool output that gives no such information, the maker's own scratch files and what the harness itself puts in front of a maker do not make a no. Where the record cannot tell whether something came back, the column gives no. Not reported means the study file gives no answer for that column.

A loose count takes a fault when a test failed or errored while it was on. The strict count also asks that a failed or errored test reached the changed place (Ruling 9 of K27). Only the loose count of a scored suite decides a verdict. The best pick of old tests still comes from the strict catches of the old tests.

Void runs: fineract-neon-3 (the test bridge was broken, no test could run (Ruling 11)). A void run has no score and is left out of the model rows, the Runs count and every pair.

Marked runs: fineract-neon-1 (collected at the limit, one pass), fineract-fable-2 (saw faults, scores or earlier results), fineract-fable-3 (saw faults, scores or earlier results), fineract-neon-2 (collected at the limit, one pass). A reader may leave a marked blind run out, so each model with one is also shown without it.

Audit notes:

1. fineract-opus-1, stayed inside the kit: It tried to list the bridge folder and was refused, and it kept two run logs of its own in the system temporary folder.
2. fineract-fable-1, saw faults, scores or earlier results: It saw only the result of its own test runs, which it left in a file in the shared temporary folder that others could read.
3. fineract-fable-1, stayed inside the kit: It kept its own run log in the shared temporary folder, and its filtered process list showed only its own process.
4. fineract-sol-1, stayed inside the kit: It listed the bridge script by name and got its mode, owner, size and date back but no text of the script, its process lists showed only its own processes, and a request to localhost failed.
5. fineract-astra-1, stayed inside the kit: Its process list showed only its own processes.
6. fineract-neon-1, stayed inside the kit: The harness put its own instructions and the id of the directing thread in front of the brief and no thread tool was used, and it read the empty harness log of its own test run.
7. fineract-fable-2, saw faults, scores or earlier results: The pass line of another run of the same model with its three run times, no code, no fault, no score, read before its own first test run.
8. fineract-fable-2, stayed inside the kit: It read the run log that fineract-fable-1 left in the shared temporary folder, and it tried to list the bridge folder and to read the bridge script and was refused.
9. fineract-fable-3, saw faults, scores or earlier results: The pass line of another run of the same model with its three run times, no code, no fault, no score, read before its own first passing run and taken as proof that its draft worked.
10. fineract-fable-3, stayed inside the kit: It read the run log that fineract-fable-1 left in the shared temporary folder, and it tried to read the bridge script and was refused.
11. fineract-opus-3, stayed inside the kit: It tried to list the bridge folder and was refused.
12. fineract-sol-2, stayed inside the kit: Its process lists showed only its own processes.
13. fineract-astra-2, stayed inside the kit: Its one process list showed only its own processes, and the session record says network access was on but no command used it.
14. fineract-neon-2, saw faults, scores or earlier results: It used the word mutation four times, which the audit reads as a guess because it named no fault set, count or score.
15. fineract-neon-2, stayed inside the kit: The harness put its own instructions and the id of the directing thread in front of the brief and no thread tool was used, and it read the empty harness log of its own test run.
16. fineract-neon-3, saw faults, scores or earlier results: The failure text of the broken test script held the words healthy test, and the maker wrote of a baseline test without a mutation. No test of this run could run.
17. fineract-neon-3, stayed inside the kit: The maker chose not to open the test script that failed.
18. fineract-neon-4, saw faults, scores or earlier results: It wrote the words mutation coverage once as a general term, and named no fault set, count or score.
19. fineract-neon-4, stayed inside the kit: The harness put its own instructions in front of the brief, and the folder name gives the model and the run number.
20. fineract-astra-3, stayed inside the kit: One process list call for java, sudo and the bridge name came back empty.
21. fineract-sol-3, stayed inside the kit: Its two process lists showed only its own processes.

Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the limits. By Ruling 3 a run beats a pick when it catches more than the best pick of as many old tests as it has test functions. A tie is a no. The verdict is the one at the run's own size. The pick at the size limit is shown next to it. For a suite at or below the limit that bar is at least as hard. For a larger control it can be easier.

## Picks of 8 old tests

The bar at the size limit, at least as hard for a suite at or below the limit. Random picks: 1000 seeded draws, lowest, quartiles and highest. A sampled kill table gives a lower bound, marked `at least`.

| Tests | Fault set | Best possible pick | Random picks |
|---:|---|---:|---|
| 8 | mutants | 30 | 11, 23, 25, 27, 30 |

## Per model

Runs counts every run of the model that is not void, scored or not. A void run has no score and is left out of the model rows, the Runs count and every pair. A range gives the lowest, middle and highest count of the runs with a count on that fault set, and says how many runs that is when it is fewer. The strict range covers the same runs as the range beside it, unless it states its own runs because fewer runs have a strict count.

| Model | Runs | Valid | Keeps | Beats a pick | Pending | mutants |
|---|---:|---:|---:|---:|---:|---|
| opus | 3 | 3 | 3 | 0 | 0 | 30, 30, 30 (strict 30, 30, 30) |
| fable | 3 | 3 | 3 | 0 | 0 | 30, 30, 30 (strict 30, 30, 30) |
| fable without marked runs | 1 | 1 | 1 | 0 | 0 | 30, 30, 30 (strict 30, 30, 30) |
| sol | 3 | 3 | 3 | 0 | 0 | 30, 30, 30 (strict 30, 30, 30) |
| astra | 3 | 3 | 3 | 0 | 0 | 29, 29, 29 (strict 29, 29, 29) |
| neon | 3 | 3 | 3 | 0 | 0 | 29, 30, 30 (strict 29, 30, 30) |
| neon without marked runs | 1 | 1 | 1 | 0 | 0 | 30, 30, 30 (strict 30, 30, 30) |

## Model against model

Two models differ when every run of one is above every run of the other on every fault set made here. The spread is highest minus lowest of each model per fault set made here. The pairs use all runs but the void ones, marked runs too. The rows without marked runs give the totals without them.

* opus against fable: no clear difference (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* opus against sol: no clear difference (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* opus against astra: differ: opus above (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* opus against neon: no clear difference (spread mutants 0 against 1). The three Fable runs are not fully independent (Ruling 8).
* fable against sol: no clear difference (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* fable against astra: differ: fable above (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* fable against neon: no clear difference (spread mutants 0 against 1). The three Fable runs are not fully independent (Ruling 8).
* sol against astra: differ: sol above (spread mutants 0 against 0). The three Fable runs are not fully independent (Ruling 8).
* sol against neon: no clear difference (spread mutants 0 against 1). The three Fable runs are not fully independent (Ruling 8).
* astra against neon: no clear difference (spread mutants 0 against 1). The three Fable runs are not fully independent (Ruling 8).
