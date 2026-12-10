# Commands

## A full run

PetStore, with Merge:

```bash
uv run lesstests record --project /path/to/petstore --suite single-agent --out runs/petstore-single
uv run lesstests coverage --recording runs/petstore-single
uv run lesstests select --recording runs/petstore-single
uv run lesstests merge --recording runs/petstore-single --out runs/petstore-single-merge
uv run lesstests bench --merge runs/petstore-single-merge --rounds 10
```

VAmPI and Restful Booker work the same way as PetStore for `record`, `coverage` and `select`. Use `--subject vampi` with the `vampi-ACM` project or `--subject restful-booker` with the `restfulBooker` project. `merge` runs on them but finds nothing to merge, since it only joins tests that send one request, and every VAmPI test also sends `/createdb`.

Fineract, with Plan in place of Merge:

```bash
JAVA_HOME=/path/to/jdk-25 uv run lesstests record --subject fineract --project /path/to/fineract --suite integration-tests --out runs/fineract
uv run lesstests plan --recording runs/fineract --out runs/fineract-plan
uv run lesstests bench --plan runs/fineract-plan --rounds 3
```

## record

| Option | What it does |
|---|---|
| `--subject` | `petstore` (the default), `vampi`, `restful-booker`, `google-drive` or `fineract` |
| `--suite` | `single-agent` or `multi-agent`, or `integration-tests` for Fineract |
| `--only` | Records only the tests whose id matches a regular expression, which is handy for a first try on a few classes. A later run without `--only` on the same folder records the rest. |
| `--code-coverage` | Runs the server with the JaCoCo agent |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

* `record` picks up where it stopped when it runs again on the same folder. It stops if the subject, suite, project, spec or image differ from the first run, or if a recorded test left the suite.
* The project is copied without its `target/` and `.git` folders, or `build/`, `.gradle/` and `.git` for Gradle, so `--out` must be outside it.
* TestNG tests need `@Test` on each method. A class level `@Test` stops the run.
* The single agent suites of VAmPI and Restful Booker do not compile as they were shipped. The copy gets two mechanical fixes. VAmPI files get the `java.util.Map` and `java.util.HashMap` imports they lack, and the Restful Booker classes take the names of their files, so `AuthTest` in `Auth.java` becomes `Auth`. The project itself stays as it is.
* A recording made with `--code-coverage` and one made without it never resume into each other. `coverage`, `select`, `merge`, `plan` and `bench` count code coverage whenever the recording has it.

## select

`select` reuses the saved coverage until the recording changes.

| Option | What it does |
|---|---|
| `--budgets` | The percentages of the suite to keep (default `75 50 25`), or `cover` for the smallest size that covers every RESTCov item the pool can reach |
| `--baselines` | The suites Selected is compared with: `random`, `length-matched-random`, `greedy`, `fast++` and `tied` (default `random length-matched-random`), see below |
| `--draws` | How many suites per budget each baseline with a seed draws (default 30) |
| `--seed` | The seed of the draws |
| `--passing-only` | Limits every pick to tests that passed alone |
| `--filling-rule` | How the places a cover leaves free get filled (default `fewest-requests`), see below |
| `--objective tests` | Picks the fewest tests that keep every item, see below |

### Baselines

Every baseline keeps as many tests as Selected at the same budget and picks from the same pool. A plain `select` runs the two random baselines. Greedy, FAST++ and the tied picks come in by name. This command gives the comparison of the scope, Selected against Random, Greedy and FAST++:

```bash
uv run lesstests select --recording runs/petstore-single --baselines random greedy fast++
```

RESTCov measures every suite once more, so the cost grows with the suites. At the default of 30 draws a plain `select` measures 61 suites per budget, this command 62, and all five baselines together 122.

| Baseline | How it picks | Picks per budget |
|---|---|---|
| `random` | Every suite of that size has the same chance. | One per draw |
| `length-matched-random` | Random, with as many tests at each exact request count as Selected. | One per draw |
| `greedy` | It keeps adding the test that reaches the most RESTCov items not reached yet. A tie goes to the test with the fewest requests, then to the lower test ID. When no test adds an item and places are left, it forgets the reached items and goes on over the tests not yet taken. | One |
| `fast++` | FAST++ of Cruciani et al. (ICSE 2019). It reads the text of the tests and no coverage. The first test is random. Each next test is drawn with a chance in proportion to its squared distance to the nearest test already taken. | One per draw |
| `tied` | Another suite that is exactly as good as Selected: as many tests, as many items, as many requests. See [Tied picks](#tied-picks). | One per draw |

Greedy counts RESTCov items only. An item of another kind in the study, such as a traffic item, never steers it. The same holds for the regression and smoke suites below.

FAST++ counts the words of two or more letters in each test, in lower case, and scales every count vector to length 1. The text of a test is its `@Test` method in the project copy of the recording. If one method of the suite cannot be found, such as in a JUnit suite, every test gets the text of its recorded requests in its place: method, path with query, and body. The report says which text was read.

FAST++ here differs from the paper and from its public code in these points:

* The paper projects the vectors to fewer dimensions to make distances cheap on huge suites. The tool skips that step and uses the exact distances.
* The paper's text weighs a word by its count. The tool scales every vector to length 1, as the public code does.
* The public code measures every distance to the first test only. The tool measures the distance to the nearest test already taken, as the paper's algorithm says.
* The paper reads whole test classes for Java. The tool reads one method, so the method name and its annotation are words of the vector. Two tests with the same body and different names are close but not equal.
* Distances are rounded to 9 decimals, so that equal texts are at distance zero exactly. A test at distance zero from a taken test is never drawn while another text is left.
* Draw `n` of FAST++ gets the seed of draw `n` of Random. Python gives both the same first number, so every FAST++ suite starts from the first test that Random drew in the same draw. The first test is still uniform over the pool, so the FAST++ mean is not biased. But the two baselines are tied draw by draw and are not independent.

### Tied picks

Selected is the answer of an exact program: the most items at the budget, then the fewest requests. Often many suites share that answer, and the solver returns one of them. Which one is the solver's choice and not part of the method. On suites where many tests reach the same items, most of what Selected keeps can hang on that choice. The baseline `tied` shows it:

```bash
uv run lesstests select --recording runs/petstore-single --baselines random tied --draws 100
```

A pick is **tied** with Selected when three counts are equal: the number of tests, the number of items the tests reach together, and the number of requests they send. The items need not be the same ones. At a budget where Selected loses items, a tied pick can lose other items, as long as it loses as many. A pick that reaches more items than Selected is not tied. Such a pick can only exist when the solver of Selected stopped inside its default gap before it reached the most items.

The three counts are the program of the default filling rule `fewest-requests`. The other filling rules fill their free places by an aim of their own, such as second hits or new values, which a tied pick would not hold. So `select` refuses `tied` together with another `--filling-rule` and says why. `--budgets cover` works: a tied pick of the smallest cover is another smallest cover with as few requests.

How one draw is made:

1. Every test of the pool gets a random weight between 0 and 1 from the seed of the draw.
2. An integer program takes, among all tied picks, the one with the lowest total weight. The three equalities are constraints of that program. The solver has to prove the lowest weight up to its tolerance of 1e-6. Two tied picks whose weights are closer than that are equal to the solver. So the pick follows from the seed, the pool and the solver version, and it repeats with the solver that `uv.lock` pins.
3. The tool counts the tests, items and requests of the drawn pick once more, without the solver. If one of the three differs from Selected, `select` stops with an error that names the budget and the draw. No draw is skipped.

One draw may take 600 seconds. If the solver has not proven the lowest weight by then, `select` stops with an error that names the budget and the draw. A pick found in that time is tied but not proven the lightest, so it is not used.

**The draws are not spread evenly over the tied picks.** Every tied pick can be drawn, because each one is the lightest for some weights. But a pick that is the lightest for more of the possible weights comes out more often. Tests that can stand in for each other, with the same items and the same requests, do get the same chance. So read the rows as "what other exact answers look like", not as a fair sample of all of them. Selected itself can be drawn too.

In both report tables the row of the tied picks reads like a Random row: the mean over the draws with the lowest and highest draw. Its name also says how many of the draws are different suites, and how many are Selected itself when there are any, like `Tied picks (97 different in 100 draws, 2 equal to Selected)`. When Selected is the only tied pick, every draw is Selected and the row says so. The items lost in total and the requests are the same in every draw by definition. The spread shows in the single criteria where items are lost, in the server code with JaCoCo, and in anything a later step measures on the saved picks. Each draw is saved in `selection.json` as a version `tied` with its tests.

The draws use the seeds of Random, one per budget and draw number, so adding the baseline or a budget changes no other suite of the study. Draw `n` of the tied picks and draw `n` of Random read the same random numbers from that seed, as FAST++ does. The first weights of a tied draw follow the numbers that chose the tests of the Random draw, so the two picks share slightly more tests than two independent picks would. The means of both baselines are not biased by this. But the two are linked draw by draw, so do not treat tied draw `n` and Random draw `n` as independent.

### Regression and smoke suites

The budget study also builds the two suites without a budget that the scope names, with the exact program of Selected. The regression suite is the fewest tests that keep every RESTCov item the pool reaches. The smoke suite is the fewest tests that keep every operation the pool reaches. The report gives their tests and requests, and the items each loses against the full suite. The exact regression suite is the same suite as `--budgets cover`.

When `greedy` is one of the baselines, Greedy builds both suites too. It stops adding tests when the set is reached, so its suites can be larger than the exact ones.

With `--passing-only` the pool is the tests that passed alone, and both suites aim at what those tests reach, not at what the full suite reaches. An item that only a failed test reaches can then never be kept, so the report counts it as lost against the full suite. `--objective tests` works the other way: there the full recording defines the required items, and a cover can be infeasible.

### Filling a leftover budget

With `select --filling-rule most-new-values`, Select keeps the smallest cover and spends the remaining places on request fields, values and statuses the kept tests haven't shown. `most-different` looks for request and response patterns outside the span of the kept tests. `random-fill` samples the remaining tests with the study seed. The two traffic rules break tied scores by full test ID. `cover-twice` gives as many items as possible a second hit and breaks ties by fewer requests. If the cover exceeds the budget, Select keeps the most items possible within that budget. The default, `fewest-requests`, uses the original solver at every size.

### Selecting the fewest tests

This keeps every RESTCov item and every observed command and mode. Among the suites with the fewest tests, Select picks one with the fewest requests.

```bash
uv run lesstests select --recording runs/fineract --objective tests --traffic commands,modes
uv run lesstests plan --recording runs/fineract --out runs/fineract-plan --objective tests --traffic commands,modes,fields,readbacks --traffic-share 0.95
```

Without `--traffic`, Select keeps RESTCov alone. With traffic enabled, the default share is 1. A share of 0.95 requires at least 95 percent of the distinct items across the enabled families together. Every RESTCov item is still required. The report gives the full and kept counts per family.

| Family | What one item means |
|---|---|
| `commands` | One operation sent one value of the `command` query parameter. |
| `modes` | One operation sent one value of a boolean or choice field. Only fields with two through twelve observed values count. Choice names end in type, method, strategy, strategyCode, rule, frequency, calculation or enabled. |
| `fields` | One operation sent a JSON leaf field. Array positions count as the same path. |
| `readbacks` | A successful POST returned an integer `resourceId`. A later successful GET of that resource returned the same top level scalar field with the same type and value in that test. |

`select --objective tests` writes the chosen tests under `groups.Select.tests` in `selection/selection.json`. Budgets, baselines, draws and seeds belong to the fixed budget study. With `--passing-only`, only passing tests may be picked. The full recording still defines the required coverage, so a cover can be infeasible.

## merge

`merge` takes `--rounds` (default 4) and `--env-file`. It refuses an `--out` inside the recording, since the recording's project copy is the source of every merge. A copy that doesn't compile only drops itself.

## plan

`plan` takes `--out` and writes the folder `bench` reads, with Original and Select only.

## bench

`bench --plan` reads a folder of `merge` or `plan`. `--merge` still works.

| Option | What it does |
|---|---|
| `--rounds` | How many rounds to run (default 10) |
| `--warmup` | How many Original runs come before the first round (default 1) |
| `--out` | The benchmark folder, by default `bench` in the merge or plan folder |
| `--no-code-coverage` | Runs a plan without the agent, such as to time what the agent costs |
| `--env-file` | A file of `NAME=value` lines the tests read, such as OAuth credentials |

`bench` keeps the runs it already made, so a stopped benchmark resumes. It refuses a folder that holds runs of another plan, and a folder with runs that had the agent switched the other way.

## faults

List the response changes that the proxy could have made in the recording. The example uses the PetStore recording from the full run above.

```bash
uv run lesstests faults --recording runs/petstore-single --out runs/families.json
```

| Option | What it does |
|---|---|
| `--recording` | Read the saved tests and the API description named in the recording |
| `--out` | Write one JSON row per family with the IDs of all tests that received a matching response |
| `--kept` | Read one kept test ID per line and print how many families lost every receiver |

## fault-plan

Draw a schedule without starting a service. Only tests that passed with no proxy errors can enter it.

```bash
uv run lesstests fault-plan --recording runs/petstore-single --size 20 --seed 25 --test-limit 3 --out runs/fault-plan.json
```

| Option | What it does |
|---|---|
| `--recording` | Read the same recording used by `faults` |
| `--out` | Write the ordered families, chosen tests and cost estimate to this JSON file |
| `--size` | Maximum number of families to draw, at least 1 |
| `--seed` | Reproduce both draws on the same recording (default 25) |
| `--test-limit` | Maximum number of distinct tests to try per family, at least 1 (default 3) |

## fault-run

Run the saved schedule against PetStore, VAmPI, Restful Booker or Fineract. Spell out `--live` in full. Without it the command prints the estimate and exits before starting the service.

```bash
uv run lesstests fault-run --plan runs/fault-plan.json --out runs/fault-results --gate --live
```

| Option | What it does |
|---|---|
| `--plan` | Read a saved fault plan |
| `--out` | Write results outside the recording. Use the same folder to resume a matching run. |
| `--live` | Start the service and execute the tests |
| `--gate` | Stop new executions if all first 20 family verdicts are `unresolved` or at least 18 of them are `client error` |
| `--env-file` | Read `NAME=value` lines for the tests |
