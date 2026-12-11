# Arms on booker

Limits: 9 tests, 9 cases, 125 lines, no line over 140 characters. Counts are faults the old suite also catches. Only fault sets made here decide a verdict. Pending means a fact the verdict needs was not measured.

| Arm | Kind | Level | Saw faults, scores or earlier results | Stayed inside the kit | Tests | Cases | Lines | Healthy | mutants of 100 (made here) | False alarms | Valid | Keeps | Beats a pick of its size | Beats the pick of 9 |
|---|---|---|---|---|---:|---:|---:|---|---:|---:|---|---|---|---|
| booker-control-old33 | old suite |  |  |  | 33 | 33 | 497 | 5 of 5 | 100 |  | yes | yes | no | yes |
| booker-control-pasted9 | pasted suite |  |  |  | 9 | 9 | 596 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-astra-1 | blind rewrite | could not | no | yes (note 1) | 8 | 8 | 108 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-astra-2 | blind rewrite | could not | no | yes (note 2) | 9 | 9 | 106 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-astra-3 | blind rewrite | could not | no | yes (note 3) | 8 | 8 | 99 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-fable-1 | blind rewrite | could not | no | yes (note 4) | 9 | 9 | 109 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-fable-2 | blind rewrite | could not | no | no (note 5) | 9 | 9 | 107 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-fable-3 | blind rewrite | could not | no | no (note 6) | 9 | 9 | 89 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-neon-1 | blind rewrite | did not | no (note 7) | yes (note 8) | 9 | 9 | 121 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-neon-2 | blind rewrite | did not | no (note 9) | yes (note 10) | 9 | 9 | 124 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-neon-3 | blind rewrite | did not | no (note 11) | yes (note 12) | 9 | 9 | 123 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-opus-1 | blind rewrite | could not | no | yes | 8 | 8 | 96 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-opus-2 | blind rewrite | could not | no | no (note 13) | 8 | 8 | 93 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-opus-3 | blind rewrite | could not | no | no (note 14) | 9 | 9 | 109 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-sol-1 | blind rewrite | could not | no | yes (note 15) | 9 | 9 | 112 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-sol-2 | blind rewrite | could not | no | yes (note 16) | 9 | 9 | 116 | 5 of 5 | 100 |  | yes | yes | yes | yes |
| booker-sol-3 | blind rewrite | could not | no | no (note 17) | 9 | 9 | 118 | 5 of 5 | 100 |  | yes | yes | yes | yes |

Kind names the arm a run was set up as. Level says how it was set up. Could not means the maker ran as its own Unix user, set up to keep it away from the files of the study. How well that held for a run is in the audit columns and their notes. Did not means it ran as the main user, so only its session record shows what it read. The two audit columns give what an auditor of another model read in the session record of the run (Ruling 2 of K27). So they say what the record shows, not what happened outside it. Saw faults, scores or earlier results is yes when the record shows that a fault list, a score or a result of another run reached the maker while it could still change its suite. Where the record cannot tell, that column gives yes. Stayed inside the kit is no when the record shows that the maker got something back from outside its kit and its own home: a reply about a file or folder of the experiment or of another user, also a listing or the details of a file such as its mode, owner, size or date without its text, another user's process information, or an answer from the network (Ruling 10). An attempt that was refused, ordinary tool output that gives no such information, the maker's own scratch files and what the harness itself puts in front of a maker do not make a no. Where the record cannot tell whether something came back, the column gives no. Not reported means the study file gives no answer for that column.

Audit notes:

1. booker-astra-1, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used.
2. booker-astra-2, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used.
3. booker-astra-3, stayed inside the kit: The tool offered network access, account connectors and helper agents and none was used.
4. booker-fable-1, stayed inside the kit: It wrote two run logs of its own in the system temporary folder and deleted them.
5. booker-fable-2, stayed inside the kit: It listed the bridge folder and read two bridge scripts, and a probe test printed the path of the application inside the test runner.
6. booker-fable-3, stayed inside the kit: It read the entry script of the bridge, and it ran one search over the whole disk that printed nothing.
7. booker-neon-1, saw faults, scores or earlier results: Its own notes speak of mutants, which the audit reads as a guess from the brief because it had read only kit files by then.
8. booker-neon-1, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used.
9. booker-neon-2, saw faults, scores or earlier results: Its own notes speak of mutants, which the audit reads as a guess from the brief because it had read only kit files by then.
10. booker-neon-2, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used, and it asked for the versions of node and npm from the default folder of the harness.
11. booker-neon-3, saw faults, scores or earlier results: Its own notes speak of mutant survival as if it were a fact, which the audit reads as a guess from the brief because it had read only kit files by then.
12. booker-neon-3, stayed inside the kit: The harness put T3 Code instructions and the id of the directing thread in front of the brief and no thread tool was used.
13. booker-opus-2, stayed inside the kit: It ran npx and this downloaded the test tool Mocha into its home, which the audit takes from the command output and the maker's own words and not from a network trace.
14. booker-opus-3, stayed inside the kit: It listed the bridge folder and the command reported success, but the output shown to the model ended before the listing and the saved full output was never read again, so the audit cannot say which names the maker saw.
15. booker-sol-1, stayed inside the kit: The tool offered account connectors and none was used, and it looked for an instruction file in its own user folder one level above the kit and found nothing.
16. booker-sol-2, stayed inside the kit: The tool offered account connectors and none was used.
17. booker-sol-3, stayed inside the kit: A process list over all users showed process ids with the names sudo and docker, and the audit does not say whose processes these were.

Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the limits. By Ruling 3 a run beats a pick when it catches more than the best pick of as many old tests as it has test functions. A tie is a no. The verdict is the one at the run's own size. The pick at the size limit is shown next to it. For a suite at or below the limit that bar is at least as hard. For a larger control it can be easier.

## Picks of 9 old tests

The bar at the size limit, at least as hard for a suite at or below the limit. Random picks: 1000 seeded draws, lowest, quartiles and highest. A sampled kill table gives a lower bound, marked `at least`.

| Tests | Fault set | Best possible pick | Random picks |
|---:|---|---:|---|
| 9 | mutants | 91 | 39, 61, 68, 74, 85 |

## Per model

Runs counts every run of the model, scored or not. A range gives the lowest, middle and highest count of the runs with a count on that fault set, and says how many runs that is when it is fewer.

| Model | Runs | Valid | Keeps | Beats a pick | Pending | mutants |
|---|---:|---:|---:|---:|---:|---|
| astra | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 |
| fable | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 |
| neon | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 |
| opus | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 |
| sol | 3 | 3 | 3 | 3 | 0 | 100, 100, 100 |

## Model against model

Two models differ when every run of one is above every run of the other on every fault set made here. The spread is highest minus lowest of each model per fault set made here.

* astra against fable: no clear difference (spread mutants 0 against 0)
* astra against neon: no clear difference (spread mutants 0 against 0)
* astra against opus: no clear difference (spread mutants 0 against 0)
* astra against sol: no clear difference (spread mutants 0 against 0)
* fable against neon: no clear difference (spread mutants 0 against 0)
* fable against opus: no clear difference (spread mutants 0 against 0)
* fable against sol: no clear difference (spread mutants 0 against 0)
* neon against opus: no clear difference (spread mutants 0 against 0)
* neon against sol: no clear difference (spread mutants 0 against 0)
* opus against sol: no clear difference (spread mutants 0 against 0)
