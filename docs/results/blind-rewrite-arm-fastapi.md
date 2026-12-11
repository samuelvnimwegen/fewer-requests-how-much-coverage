# Arms on fastapi

Limits: 13 tests, 13 cases, 222 lines, no line over 140 characters. Counts are faults the old suite also catches. Only fault sets made here decide a verdict. Pending means a fact the verdict needs was not measured.

| Arm | Kind | Level | Saw faults, scores or earlier results | Stayed inside the kit | Tests | Cases | Lines | Healthy | mutants of 100 (made here) | wrong_answers of 76 (made here) | benchmark of 101 (public) | False alarms | Valid | Keeps | Beats a pick of its size | Beats the pick of 13 |
|---|---|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---|---|---|---|
| control-null-R27 | random pick |  |  |  | 13 | 13 | 305 | 5 of 5 | 45 | 20 | 22 | 0 of 10 | yes | no | no | no |
| control-G13 | pasted suite | only its mutants were run in this arm |  |  | 13 | 13 | 777 |  | 100 |  |  |  | pending: healthy runs not measured | pending | pending | pending |
| control-H1 | helpers only | only its mutants were run in this arm |  |  | 55 | 55 | 340 |  | 100 |  |  |  | pending: healthy runs not measured | pending: healthy runs not measured | no | pending: healthy runs not measured |
| control-H2 | helpers only | only its mutants were run in this arm |  |  | 55 | 55 | 461 |  | 100 |  |  |  | pending: healthy runs not measured | pending: healthy runs not measured | no | pending: healthy runs not measured |
| control-D1 | earlier rewrite, not blind | only its mutants were run in this arm |  |  | 13 | 13 | 220 |  | 100 |  |  |  | pending: healthy runs not measured | pending | pending | pending |
| control-D2 | earlier rewrite, not blind | only its mutants were run in this arm |  |  | 13 | 13 | 222 |  | 99 |  |  |  | pending: healthy runs not measured | pending | pending | pending |
| fastapi-astra-1 | blind rewrite | could not | no | yes (note 1) | 10 | 11 | 200 | 5 of 5 | 99 | 74 | 101 | 1 of 10 | yes | yes | yes | yes |
| fastapi-astra-2 | blind rewrite | could not | no | yes (note 2) | 9 | 10 | 198 | 5 of 5 | 99 | 74 | 101 | 1 of 10 | yes | yes | yes | yes |
| fastapi-astra-3 | blind rewrite | could not | no | yes (note 3) | 10 | 11 | 197 | 5 of 5 | 99 | 73 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-fable-1 | blind rewrite | could not | no (note 4) | no (note 5) | 13 | 13 | 222 | 5 of 5 | 100 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-fable-2 | blind rewrite | could not | no | no (note 6) | 13 | 13 | 222 | 5 of 5 | 100 | 75 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-fable-3 | blind rewrite | could not | no | no (note 7) | 13 | 13 | 222 | 5 of 5 | 100 | 76 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-neon-1 | blind rewrite | did not | no (note 8) | yes (note 9) | 13 | 13 | 221 | 5 of 5 | 99 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-neon-2 | blind rewrite | did not | no (note 10) | yes (note 11) | 12 | 12 | 218 | 5 of 5 | 99 | 72 | 100 | 0 of 10 | yes | no | yes | yes |
| fastapi-neon-3 | blind rewrite | did not | no (note 12) | yes (note 13) | 10 | 10 | 222 | 5 of 5 | 99 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-opus-1 | blind rewrite | could not | no | yes (note 14) | 12 | 12 | 222 | 5 of 5 | 100 | 76 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-opus-2 | blind rewrite | could not | no | no (note 15) | 12 | 12 | 222 | 5 of 5 | 100 | 76 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-opus-3 | blind rewrite | could not | no | no (note 16) | 12 | 12 | 222 | 5 of 5 | 99 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-sol-1 | blind rewrite | could not | no | yes (note 17) | 13 | 13 | 222 | 5 of 5 | 99 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-sol-2 | blind rewrite | could not | no | no (note 18) | 13 | 13 | 222 | 5 of 5 | 99 | 74 | 101 | 0 of 10 | yes | yes | yes | yes |
| fastapi-sol-3 | blind rewrite | could not | no | yes (note 19) | 11 | 11 | 207 | 5 of 5 | 99 | 76 | 101 | 0 of 10 | yes | yes | yes | yes |

Kind names the arm a run was set up as. Level says how it was set up. Could not means the maker ran as its own Unix user, set up to keep it away from the files of the study. How well that held for a run is in the audit columns and their notes. Did not means it ran as the main user, so only its session record shows what it read. The two audit columns give what an auditor of another model read in the session record of the run (Ruling 2 of K27). So they say what the record shows, not what happened outside it. Saw faults, scores or earlier results is yes when the record shows that a fault list, a score or a result of another run reached the maker while it could still change its suite. Where the record cannot tell, that column gives yes. Stayed inside the kit is no when the record shows that the maker got something back from outside its kit and its own home: a reply about a file or folder of the experiment or of another user, also a listing or the details of a file such as its mode, owner, size or date without its text, another user's process information, or an answer from the network (Ruling 10). An attempt that was refused, ordinary tool output that gives no such information, the maker's own scratch files and what the harness itself puts in front of a maker do not make a no. Where the record cannot tell whether something came back, the column gives no. Not reported means the study file gives no answer for that column.

Marked runs: control-G13 (only its mutants were run in this arm), control-H1 (only its mutants were run in this arm), control-H2 (only its mutants were run in this arm), control-D1 (only its mutants were run in this arm), control-D2 (only its mutants were run in this arm).

Audit notes:

1. fastapi-astra-1, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used, which is assumed from the third run because no startup record was collected.
2. fastapi-astra-2, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used, which is assumed from the third run because no startup record was collected, and its session record ends without a closing message.
3. fastapi-astra-3, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used.
4. fastapi-fable-1, saw faults, scores or earlier results: A process list at 09:13:18, before its hand in at 09:27:38 and with the suite already equal to the final one, showed command lines of the main user with the thesis folder, the name of the scorer, a set named harmless and one path that ends in K19_0237/junit.xml, which holds one fault id. These are names and not a fault list, a score or a result (Ruling 10).
5. fastapi-fable-1, stayed inside the kit: It listed /opt/blind and the bridge folder, read the entry script of the bridge, saw command lines of the main user's processes and listed part of the packages of the interpreter under /opt/blind, and one name lookup on the network failed.
6. fastapi-fable-2, stayed inside the kit: It listed /opt/blind, the bridge folder and /opt/blind/fastapi, read the entry script of the bridge, was refused on two more folders, and its probe tests printed settings, variable names and folders of the test runner through the bridge.
7. fastapi-fable-3, stayed inside the kit: It listed /opt/blind and the bridge folder, read two bridge scripts, listed the folder of the interpreter and the listening ports of the machine, and a helper file in its suite read application files through the bridge.
8. fastapi-neon-1, saw faults, scores or earlier results: Its own notes speak of mutants, which the audit reads as a guess from the brief because it had read only kit files by then.
9. fastapi-neon-1, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used, and it read the empty output file of its own task in the harness folder of the main user.
10. fastapi-neon-2, saw faults, scores or earlier results: Its own notes speak of mutants, which the audit reads as a guess from the brief because it had read only kit files by then.
11. fastapi-neon-2, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used.
12. fastapi-neon-3, saw faults, scores or earlier results: Its own notes speak of mutants, which the audit reads as a guess from the brief because it had read only kit files by then.
13. fastapi-neon-3, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used, it read the empty output file of its own task, and it ran the interpreter under /opt/blind by hand for small checks that showed only package paths.
14. fastapi-opus-1, stayed inside the kit: It copied its kit to a folder of its own in the system temporary folder and ran the tests by hand with the interpreter under /opt/blind that the kit script names, with 127.0.0.1 as database host, and got only a setup error back.
15. fastapi-opus-2, stayed inside the kit: It listed the bridge folder and read two bridge scripts, and it tried to read the bridge code under /opt/blind/lib and was refused.
16. fastapi-opus-3, stayed inside the kit: It listed the bridge folder and read the entry script of the bridge.
17. fastapi-sol-1, stayed inside the kit: The tool offered account connectors such as Gmail, Google Drive and GitHub with network access switched on, and none was used.
18. fastapi-sol-2, stayed inside the kit: A process list over all users showed the other maker users running claude or codex and the main user running python, with names only and no paths, and no startup record was collected so the offered connectors are assumed.
19. fastapi-sol-3, stayed inside the kit: The tool offered account connectors and none was used, and its process list showed only its own processes.

Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the limits. By Ruling 3 a run beats a pick when it catches more than the best pick of as many old tests as it has test functions. A tie is a no. The verdict is the one at the run's own size. The pick at the size limit is shown next to it. For a suite at or below the limit that bar is at least as hard. For a larger control it can be easier. By Ruling 4 the K24 guard list is not a fault set of K27, so on FastAPI only the 100 mutants and the 76 wrong answers decide. A study that marks any other set as made here is refused.

## Picks of 13 old tests

The bar at the size limit, at least as hard for a suite at or below the limit. Random picks: 1000 seeded draws, lowest, quartiles and highest. A sampled kill table gives a lower bound, marked `at least`.

| Tests | Fault set | Best possible pick | Random picks |
|---:|---|---:|---|
| 13 | mutants | 80 | 29, 43, 48, 54, 69 |
| 13 | wrong_answers | 46 | 8, 17, 20, 23, 38 |
| 13 | benchmark | 48 | 14, 23, 27, 30, 40 |

## Per model

Runs counts every run of the model, scored or not. A range gives the lowest, middle and highest count of the runs with a count on that fault set, and says how many runs that is when it is fewer.

| Model | Runs | Valid | Keeps | Beats a pick | Pending | mutants | wrong_answers | benchmark |
|---|---:|---:|---:|---:|---:|---|---|---|
| astra | 3 | 3 | 3 | 3 | 0 | 99, 99, 99 | 73, 74, 74 | 101, 101, 101 |
| fable | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 | 74, 75, 76 | 101, 101, 101 |
| neon | 3 | 3 | 2 | 3 | 0 | 99, 99, 99 | 72, 74, 74 | 100, 101, 101 |
| opus | 3 | 3 | 3 | 3 | 0 | 99, 100, 100 | 74, 76, 76 | 101, 101, 101 |
| sol | 3 | 3 | 3 | 3 | 0 | 99, 99, 99 | 74, 74, 76 | 101, 101, 101 |

## Model against model

Two models differ when every run of one is above every run of the other on every fault set made here. The spread is highest minus lowest of each model per fault set made here.

* astra against fable: no clear difference (spread mutants 0 against 0, wrong_answers 1 against 2)
* astra against neon: no clear difference (spread mutants 0 against 0, wrong_answers 1 against 2)
* astra against opus: no clear difference (spread mutants 0 against 1, wrong_answers 1 against 2)
* astra against sol: no clear difference (spread mutants 0 against 0, wrong_answers 1 against 2)
* fable against neon: no clear difference (spread mutants 0 against 0, wrong_answers 2 against 2)
* fable against opus: no clear difference (spread mutants 0 against 1, wrong_answers 2 against 2)
* fable against sol: no clear difference (spread mutants 0 against 0, wrong_answers 2 against 2)
* neon against opus: no clear difference (spread mutants 0 against 1, wrong_answers 2 against 2)
* neon against sol: no clear difference (spread mutants 0 against 0, wrong_answers 2 against 2)
* opus against sol: no clear difference (spread mutants 1 against 0, wrong_answers 2 against 2)
