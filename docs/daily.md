# A small REST suite on push and a full run at night

A fixed list of kept tests misses tomorrow's tests. Let the runner discover
the suite on every push. Leave out a test only when its id and test file
still match and the same is true of every kept test that covers it.

**A daily run can miss a bug that only a left out test finds.** This also holds for a bug
that you fixed before. Tests that look alike in their traffic can still check different
things, such as the limit of a value or one field of the answer. Keep the full run at night
and before a release.

## Is it worth it for your suite?

Time a full run and a daily run before you set this up. Starting the runner and loading the
application takes the same time in both, and a daily run also compares files.

| Your suite | What to do |
|---|---|
| Runs in seconds | Run everything on each push. A daily run can take just as long |
| Most commits change shared test helpers | Run everything. The plan is out of use after a few commits |
| A JavaScript test helper computes the name of an import | Run everything. A daily run would do the same each time |
| Every bug must show on the push itself | Run everything |
| Takes minutes, and most commits leave the test files alone | Use a daily run on a push and a full run at night |
| The same, but with no full run at night | Add [`--rotate`](#run-left-out-tests-in-turns), and run everything before a release |

A recording with repair runs the suite several times, so it has to serve many pushes to earn that
back. Run [`daily --check`](#check-whether-to-record-again) on each push and record again when it asks,
outside the push job so that nobody waits for it. A recording every night is simpler, but costs more computer time.
On a busy day the plan of last night can be out of use after the first commits.

## Make the plan locally

For clients such as Flask `test_client()`, skip to [direct pytest clients](#direct-pytest-clients).
For Supertest, see [Jest](javascript.md#jest-and-supertest-in-one-process) or [Vitest](javascript.md#vitest).
For Java, see [JUnit and TestNG](#junit-and-testng).

For a separate HTTP server, [install the wheel](quick-start.md#install-in-your-project) in the pytest
environment. Run from the project root. Start a clean API on port 8000.
Tests must read the client port from `API_PORT`. During recording the tool
sets it to the proxy port. Keep the server on its own port.
For a persistent API, [reset it before each run](commands.md#auto).

```bash
export API_PORT=8000
LESSTESTS_SOURCES=1 lesstests auto --upstream "$API_PORT" --out run --repair -- python -m pytest tests &&
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json
```

Use a new folder and output file each time. For a separate [recording](any-suite.md),
set `LESSTESTS_SOURCES=1` on the test process, then join and reduce as usual.
Without repair, use the pick file such as `run/pick/cover.txt` as `--kept`.
Check that the smaller suite works on its own.

Keep `reduction.json` with the pick. For a recording made with `LESSTESTS_SOURCES=1` it saves item numbers per test, including the
routes and observed checks used by that reduction. For a separate repair, pass
the folder from `reduce`, for example `lesstests daily --run run --pick pick --kept checked/repaired.txt --out daily.json`.
The list must include a complete pick. Repair can add tests. If an older reduction
lacks the items, run `reduce` again with the same options on the original joined recording.

### Direct pytest clients

[Install the wheel](quick-start.md#install-in-your-project). Start in the project root.
Use a fresh app for each run. If pytest starts workers from `pytest.ini`, run
`export PYTEST_ADDOPTS="-n 0"` in this shell first. Keep any other options you need.
This keeps recording, repair and daily serial. A session login then runs once per
pytest process. With several workers it can run once on each worker.

```bash
LESSTESTS_SOURCES=1 lesstests auto --in-process --out run --repair -- python -m pytest tests &&
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json &&
python -m pytest tests -p lesstests.suite.plugin --lesstests-daily daily.json
```

To see why a test can stay out, run `lesstests why test_name --recording run/suite.jsonl --pick run/pick`.
On later pushes run only the last line with the same settings. See the
[GitHub Actions example](#github-actions) for a nightly recording and a daily run.
For a manual recording, set `LESSTESTS_SOURCES=1` on pytest, keep `run/suite.jsonl` separate
from proxy logs and skip `join`.

You can also [record with several workers](pytest.md#when-the-client-calls-the-app-directly-or-uses-an-aiohttp-test-server).
Only the daily run itself has to be serial then, so add `-n 0` there.

Review `daily.json` before committing it. A checksum catches accidental edits.
If a merge changes the file or an earlier plan has no checksum, make a new plan
with `lesstests daily` as shown above. Use plans only from a trusted source.
It holds the recording time, test ids,
SHA256 hashes of test files, a list of covering ids for each dropped test and the
relative paths of Python files that the suite read as data. A JavaScript or Java plan holds the
relative paths and hashes of the helpers, data and settings of the tests.
Even an id can expose a secret in a parameter. Never commit or upload the run
folder, logs, reports or credentials. Ignore them in Git.

## Plain shell

Run the first command on a push and the second at night and before release.
Use a clean API each time and the same test configuration as the recording.

```bash
python -m pytest tests -p lesstests.suite.plugin --lesstests-daily daily.json
python -m pytest tests
```

A small run prints a line like `3 ran, 1 left out, 1 new or changed, recording 2d 4h old`.
A new id, including a new parameter row, runs. Changing a test file brings back
all its tests. A missing or changed covering test also brings back its copies.
If a required covering test skips, the small run fails.

## Check whether to record again

From the same project root as the recording, run the following command.
It reads local files without importing tests, calling the API or starting a runner.

```bash
lesstests daily --check daily.json
```

For JVM plans, compile first. With Gradle test fixtures or test jars, build those jars too, for example with
`./gradlew testClasses testFixturesJar`.

The line shows the age and the number of planned omissions lost, including
those affected by edits to a covering file. Both percentages use the original
number of planned omissions. Missing files include unreadable files and paths
outside the current folder. A test in an edited file is **changed or possibly
removed**. If a shared file brings back every test, a second line names it. For pytest that line
only covers Python files that the suite read as data.
For exact counts of gone ids, add `--current ids.txt` with a complete
current list, one runner id per line. Without discovery the check cannot see
new tests or tell which methods remain in an edited file.

Exit 1 means at least half the planned omissions are lost or there were none.
If the plan never saved any tests, run the full suite until it changes. Otherwise record again. Exit 0 means keep the plan. A missing or broken plan gives exit 2.
Age alone does not trigger a new recording.

## Run left out tests in turns

A bug can break only a left out test whose requests look like those of a kept test. With `--rotate 7` each left out test
still runs on one of every 7 workdays. This finds such a bug some workdays later, not on the push itself.
It needs a daily run on each workday. A turn on a day without a run is lost until the next turn.

```bash
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json --rotate 7
```

The turn follows from the test id and the date in UTC, so every machine chooses the same tests. Saturday and Sunday
repeat the turns of Friday. Rows of a pytest function and of `test.each` take turns apart. A JUnit or TestNG method runs with all its rows.
The run ends with `3 of these ran because it was their turn. Repeat this choice with LESSTESTS_DAY=2026-12-28.`
Set that variable to repeat a red run on another day. An older lesstests refuses a plan with `--rotate`.

## GitHub Actions

Save this as `.github/workflows/api.yml` on the default branch. The nightly job runs
the full suite, repairs the pick and uploads only `daily.json`. A pull request reads
the latest successful scheduled run of this workflow on the default branch.
It cannot supply its own plan through a pull request artifact.

Use this only when every test id is safe to share with anyone who can read the
repository, including parameter values. Use dummy data. Keep credentials, raw
recordings and runner logs out of artifacts. Use `pull_request` with read access
and no secrets for the tests. Do not use `pull_request_target` to run a contributor's code.

Here `requirements-ci.txt` installs pytest, your dependencies and a pinned build
of lesstests with `daily --check`. The [counter example](../examples/test_counter.py)
works as `tests/test_counter.py`. Its fixture starts a clean API on `COUNTER_PORT`
for each run. Tests connect to `API_PORT`, which the recorder changes to the proxy
port. Replace the server setup for your API. Keep the two jobs in the same project root.

For a direct client, remove the two port variables and replace `--upstream "$API_PORT"`
with `--in-process`. If pytest starts workers by default, put `PYTEST_ADDOPTS: "-n 0"`
under the workflow's `env` so both jobs use the same serial setup. Otherwise remove
the empty `env` block.

```yaml
name: REST tests
on:
  schedule:
    - cron: "17 2 * * *"
  pull_request:

permissions:
  contents: read

env:
  COUNTER_PORT: "8000"
  API_PORT: "8000"

jobs:
  full:
    if: github.event_name == 'schedule'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.13"
      - run: python -m pip install -r requirements-ci.txt
      - name: Record, repair and export
        run: |
          run="$RUNNER_TEMP/recording"
          LESSTESTS_SOURCES=1 lesstests auto --upstream "$API_PORT" --out "$run" \
            --repair -- python -m pytest tests
          lesstests daily --run "$run" --kept "$run/checked/repaired.txt" \
            --out "$RUNNER_TEMP/daily.json"
      - uses: actions/upload-artifact@v7
        with:
          name: daily-plan
          path: ${{ runner.temp }}/daily.json
          if-no-files-found: error
          retention-days: 7

  small:
    if: github.event_name == 'pull_request'
    runs-on: ubuntu-latest
    permissions:
      contents: read
      actions: read
    steps:
      - name: Find a successful nightly run
        id: nightly
        env:
          GH_TOKEN: ${{ github.token }}
          BRANCH: ${{ github.event.repository.default_branch }}
        run: |
          id=$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/workflows/api.yml/runs" \
            -f event=schedule -f branch="$BRANCH" -f status=success -F per_page=1 \
            --jq '.workflow_runs[0].id // empty')
          if [ -z "$id" ]
          then
            echo "::error::No successful nightly run. Check the full job."
            exit 1
          fi
          echo "id=$id" >> "$GITHUB_OUTPUT"
      - uses: actions/download-artifact@v8
        with:
          name: daily-plan
          github-token: ${{ github.token }}
          run-id: ${{ steps.nightly.outputs.id }}
          path: ${{ runner.temp }}/plan
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.13"
      - run: python -m pip install -r requirements-ci.txt
      - name: Check the plan and run the tests
        run: |
          plan="$RUNNER_TEMP/plan/daily.json"
          python - "$plan" <<'PY'
          import json
          import sys
          import time
          from pathlib import Path
          recorded = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["recorded"]
          if not 0 <= time.time() - recorded < 48 * 3600:
              sys.exit("Plan is at least 48 hours old or dated in the future. Check the nightly job.")
          PY
          if lesstests daily --check "$plan"
          then
            python -m pytest tests -p lesstests.suite.plugin --lesstests-daily="$plan"
          else
            code=$?
            if [ "$code" -ne 1 ]
            then
              exit "$code"
            fi
            echo "Too many planned omissions lost. Running the full suite."
            python -m pytest tests
          fi
```

The plan is outside the project here, so keep the `=` before its path. With a space, pytest can take another
folder as the root of the project, and then every test runs.

Wait for the first successful night before requiring the small job. A missing
or expired artifact stops the job. The 48 hour limit is an example policy
based on the recording time, independent of artifact retention. If a valid
plan has lost at least half its omissions, or has none, this example runs
everything so edits on a pull request can still pass. Other check errors stop
the job. Rerun a failed night after fixing the cause, then rerun the pull request job.

Keep the filename in the [workflow lookup](https://docs.github.com/en/rest/actions/workflow-runs#list-workflow-runs-for-a-workflow)
in sync with the workflow. The [artifact download](https://github.com/actions/download-artifact#download-artifacts-from-other-workflow-runs-or-repositories)
uses the selected run id and read access to Actions.

## Other runners and limits

For Mocha, Jest and Vitest, use the [JavaScript helper](javascript.md).
Set `LESSTESTS_SOURCES=1` on the Node recording command. After export run
`node "$JS" "$RUNNER" --daily daily.json` with the same runner arguments.
A test stays out only while its own file and the files of its covering tests are
unchanged and part of the run. With Jest and Vitest those can be different files. The
helper asks the runner for its list of files first. In a Vitest shard, or without that
list, only tests in the same file can cover one another.
When the run ends, every covering test must have passed in it. If one failed, was skipped
or did not run, the command fails and names it. A name filter such as `-t` can cause this.
Leave out watch mode. **Run the full Playwright suite.** Its helper
can replay a list of selected ids but cannot safely exclude individual tests
while still discovering new ones.

The rules below read the text of the settings and the tests and do not run them, so keep a full run every night.

A change of a helper, a data file, a snapshot or the settings brings back every JavaScript test. The run
prints the first one that changed. The [table below](#what-counts-as-a-change) lists them. If a helper has an
import that depends on running the code, such as `require(name)`, or that has no file, every run is a full run. In
a test file this holds only for the tests of that file. `lesstests daily --run` names such test files.

The settings count with every file they load, such as a base config, a preset or a setup file. A path written out,
a template with `__dirname` and `path.join` or `path.resolve` with fixed parts are followed. If a part of such a path
is only known while the settings run, as in `path.join(process.env.HOME, "setup.js")`, every run is a full run and
names the settings file. Write the path out to use the plan. A linked folder inside a test folder counts like a
normal one, but a link out of the project makes every run a full run.

In a package of a larger repository, a file outside the current folder counts too if the settings or the tests load it,
such as `../../jest.preset.js`. If the settings name a folder there, such as `../web`, every run is a full run. A
package of the same repository counts with all its scripts, JSON and YAML files if a test, a helper or the settings
import it by its name and the application does not. A package with a `start` or `serve` command, with an `app`,
`main` or `server` file or with a script that calls `.listen(` is an application itself, so its changes go unseen. The
recording names such packages. For a package with a mock server, use a folder name with `test` as a word, such as
`test-kit`. Then it counts.

If the suite itself writes a file that a test names, such as a JSON database, each new content brings back every
test. A JSON, YAML or CSV file that it writes into a test folder does the same in a fresh clone, where that file is
missing, also if no test names it. The run names the file or folder. Let the suite write to a temporary folder to use the plan.

### What counts as a change

Application code does not count, because the tests are there to check it. With pytest and
JavaScript a file that only tests import counts as a helper though, so each change of it brings its tests back.
With pytest, a file that makes the application, such as an `app.py` with `Flask(...)`, is application code even then.
The part on [pytest](#pytest) has the exact rule.

Record again and make a new plan after an update of lesstests. A plan from an older recording
can hold fewer files, and a new plan from that recording does not help. With such a plan every JavaScript test runs, and
the output says so. All tests of a Java module run if it has a file that the recording does not hold.

| Runner | Brings tests back | Goes unseen |
| --- | --- | --- |
| pytest | The test file, its `conftest.py` files and helpers, and in a `test/` or `tests/` folder all JSON, YAML and CSV files. See [pytest](#pytest). | Other data files, packages and settings outside the test folder. |
| Mocha, Jest, Vitest | The test file. Every script in the test folder that holds no tests, with all JSON, YAML, CSV and snapshot files there. Any file there that a test or helper names. A data file elsewhere in the project whose name with its extension, such as `pets.json`, stands in a test or helper. If more than five files have that name, the test always runs. The bare names `package.json`, `tsconfig.json`, `README.md` and lock files do not count. With Jest and Vitest every `__mocks__` folder. Relative imports outside that folder that the application does not use, also through `jest.requireActual`, `vi.importActual`, a mock with a path or `createRequire`. The settings of the runner and of Babel, and the files they name or load. The files `.env`, `.env.local`, `.env.test` and `.env.test.local`. | Paths that a test or helper builds while it runs, a script that only `require.resolve`, `proxyquire`, `rewire` or a `@jest-environment` comment names, a setup file that the application also imports, other `.env` files, such as those of `envDir` or `--mode`, paths that the settings build in another way than named above, a settings file without `config` in its name that exports a function or the result of a call, a data file without an extension, a data file in a `build`, `dist` or `coverage` folder or in a folder that starts with a dot, snapshots that `snapshotResolver` puts outside the test folder, `tsconfig.json`, installed packages in `node_modules`, a linked package that the application also imports or that is an application itself, and files that only an environment variable names. |
| JUnit, TestNG | The compiled test class with its nested classes. Every class of the tests that holds no tests, such as a base class, a helper or a provider. Every test class that another class or a test resource names. All resources of the tests, such as JSON, SQL or `application-test.yml`. The same from another module whose test classes this one uses. Every `pom.xml`, Gradle script, `gradle.properties`, version catalog and lock file of the project, `versions.properties`, `gradle/verification-metadata.xml` and all files in `buildSrc`, `build-logic` and `.mvn`. Every file of the project that a `pom.xml` or Gradle script names in full, such as `config/test.properties` or `testng.xml`. Data files in `src/test/java`, `src/test/kotlin` and `src/test/groovy`. | Other data files that a test reads by path, such as `fixtures/pets.json`, if no build file names them in full. Files in a folder that only the build names. Normal classes of another module that name no test library, options on the command line, environment variables and settings in the home folder. |
| Playwright, `node:test`, Bun, Deno | No daily plan. Run the full suite. | |

A JavaScript test folder is the outermost folder with `test`, `tests`, `__tests__`, `spec`, `specs` or `e2e` as
a word in its name. The application is every script that no test reaches, an `index`, `app`, `main` or `server`
file next to `package.json` or in its `src`, `lib` or `app` folder, and all that these import. A script that only
tests import counts as a helper, even in `src/`.

### JUnit and TestNG

For tests that read the port of a separate server from `API_PORT`, one command records and checks the pick.

```bash
LESSTESTS_SOURCES=1 lesstests auto --upstream "$API_PORT" --out run --repair -- mvn test &&
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json
```

For other clients and Gradle, follow the [Java recording steps](jvm.md) and set `LESSTESTS_SOURCES=1` on the
printed command. Join, reduce and export with `daily` as above.

For the daily run, point the tests directly at a clean API. Use one test task at a time and choose one of these commands.

```bash
lesstests daily-jvm --runner junit --plan daily.json -- mvn test
lesstests daily-jvm --runner testng --plan daily.json -- ./gradlew test
```

Either framework works with either build tool. The command builds a temporary
listener using the local jars or `--classpath`. It filters exact `Class#method`
ids at discovery. New and renamed methods run. The build must report a passing
result for each covering method or the command fails. Use serial tests and
disable retries. JUnit containers such as test factories stay in the run. Use
Surefire 3 for JUnit. Surefire 2.22.2 follows the plan only if `junit-platform-launcher` for your JUnit version is a
test dependency. Without it every test runs and the output says 0 left out.

The listener hashes the compiled test class. This works for
Java and Kotlin without guessing the source path. A change to that class, or to a class nested in it,
brings back its methods. The plan also holds every other file in the folders with the compiled tests and their
resources, except test classes that no other class names. If one of those files changes, every method of that module runs and
the output names the file. A class without a test annotation of its own counts as such a file, so an edit of a
test class that only inherits its tests brings back everything. Classes named only in a suite class or a `testng.xml` do not count as named,
nor do names in a resource of 1 MB or more. An edit of a `testng.xml` in the test resources, or of one that the build
names, brings back everything.
Use the same build tool, JDK and compiler settings as the recording. A change to any of them can change the bytes.
A resource that each build writes anew, such as one with the build time, brings back every test each time. The output
names it. Give it a fixed value in test builds and record again.
Several modules can share one plan. A change in the test files of a module then brings back the tests of that module only. If a module
uses the test classes, test jar or Gradle test fixtures of another one, these count for both. The normal classes of
another module count when one of them names JUnit, TestNG or REST Assured. If the test process does not show which
classes it uses, every test of the module runs. A test whose covering test sits in another module only stays out if
that module ran earlier in the same build and the covering test passed unchanged.

### pytest

A test counts the `conftest.py` files that pytest loaded for it, from its root down to the test folder.

**In a `test/` or `tests/` folder.** The outermost one on the path counts. All helpers and all JSON, YAML and CSV files in
it count, also below a linked folder. Files matching pytest's `python_files` count when the test, a fixture or
a helper imports them. Star imports and dynamic imports can bring back extra tests.

**Outside such a folder,** for example in `e2e/` or a Django app. The test file counts, and tests at the root also check
the Python files there. If an import depends on running the code, such as `import_module(name)`, the test always runs.
Data files next to these tests go unseen.

**Helpers in other folders** count for both. A helper is a Python file that a test, its `conftest.py` files or their
helpers import, in any folder of the project, and that no application file imports or names in text such as `"shop.urls"`.
In a test folder an import that depends on running the code adds nothing to this list.

**A file that makes the application** is no helper, also when only tests import it. The same holds for all that it
imports. In doubt the file counts as a helper. These files make the application:

* A file that imports `Flask`, `FastAPI` or the like from the framework and calls it.
* A file that a Python command starts in a `Procfile`, in `CMD` or `ENTRYPOINT` of a `Dockerfile`, or in `command` or
  `entrypoint` of a compose file.
* A file that `[project.scripts]` names.

Such a file still counts in a folder with tests, or with `test`, `fake`, `mock`, `stub` or `helper` in its path. It also
counts if it calls the class by another name, such as `Payments(...)` for a class built on `Flask`.
**Give a helper outside the test folders such a name if it builds a small application for the tests, or its changes go
unseen. Keep test data out of a file that starts the application, because a change of it goes unseen too.**

**Python files read as data.** If the recorded suite read a Python file of the project this way, or listed a folder below
`test/` or `tests/`, a change of that file or of the file names in that folder brings back every test. The same happens if
the application or a helper does the reading, for example when a test serves the whole `tests` folder as static files. An
edit of a test file that was served then brings back all tests. Let such a test serve a small folder of its own. Reads by
other programs go unseen.

### Limits

Only passing tests with requests and with every recorded item covered can
be left out, even with a percentage budget. Matching traffic does not prove
matching assertions. Skipping an earlier test can leave the client or server in a
different state during the daily run even if every remaining test passes.

A Python file that the suite read as data can bring back every test. See [pytest](#pytest).

Other files, indirect loading and the API can change unseen, and `daily --check` can miss command line settings.
Run the full suite after such changes. Record again then and periodically, review the new plan and
replace the old one only after both runs pass.
