# A small REST suite on push and a full run at night

A fixed list of kept tests misses tomorrow's tests. Let the runner discover
the suite on every push. Leave out a test only when its id and test file
still match and the same is true of every kept test that covers it.

## Make the plan locally

Install a [build with the daily command](quick-start.md) in the pytest
environment. Run from the project root. Start a clean API on port 8000.
Tests must read the client port from `API_PORT`. During recording the tool
sets it to the proxy port. Keep the server on its own port.
For a persistent API, [reset it before each run](commands.md#auto).

```bash
export API_PORT=8000
LESSTESTS_SOURCES=1 lesstests auto --upstream "$API_PORT" --out run --repair -- python -m pytest tests
lesstests daily --run run --kept run/checked/repaired.txt --out daily.json
```

Use a new folder and output file each time. For a separate [recording](any-suite.md),
set `LESSTESTS_SOURCES=1` on the test process, then join and reduce as usual.
Without repair, use the pick file such as `run/pick/cover.txt` as `--kept`.
Check that the smaller suite works on its own.

Review `daily.json` before committing it. A checksum catches accidental edits.
If a merge changes the file or an earlier plan has no checksum, make a new plan
with `lesstests daily` as shown above. Use plans only from a trusted source.
It holds the recording time, test ids,
SHA256 hashes of test files and a list of covering ids for each dropped test.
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

For JVM plans, compile first and run the check from the test class root, for
example `target/test-classes` or `build/classes/java/test`. Give the plan path
relative to that folder or use an absolute path.

The line shows the age and the number of planned omissions lost, including
those affected by edits to a covering file. Both percentages use the original
number of planned omissions. Missing files include unreadable files and paths
outside the current folder. A test in an edited file is **changed or possibly
removed**. For exact counts of gone ids, add `--current ids.txt` with a complete
current list, one runner id per line. Without discovery the check cannot see
new tests or tell which methods remain in an edited file.

Exit 1 means record again. At least half the planned omissions are lost or
none remain. Exit 0 means keep the plan. A missing or broken plan gives exit 2.
Age alone does not trigger a new recording.

## GitHub Actions

Save this as `.github/workflows/api.yml`. Here `requirements-ci.txt` installs
pytest, the suite dependencies and a pinned build of lesstests with `daily`.
Here a fixture starts the API on port 8000. Adjust that setup for your project.

```yaml
name: REST tests
on:
  push:
  schedule:
    - cron: "17 2 * * *"
permissions:
  contents: read
env:
  API_PORT: "8000"
jobs:
  small:
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install -r requirements-ci.txt
      - run: python -m pytest tests -p lesstests.suite.plugin --lesstests-daily daily.json
  full:
    if: github.event_name == 'schedule'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install -r requirements-ci.txt
      - run: python -m pytest tests
```

## Other runners and limits

For Mocha, Jest and Vitest, use the [JavaScript helper](any-suite.md#javascript-and-typescript-api-suites).
Set `LESSTESTS_SOURCES=1` on the Node recording command. After export run
`node "$JS" "$RUNNER" --daily daily.json` with the same runner arguments.
Only tests collected together can cover one another. With Jest and Vitest
this can mean one file at a time. **Run the full Playwright suite.** Its helper
can replay a list of selected ids but cannot safely exclude individual tests
while still discovering new ones.

### JUnit and TestNG

Follow the [Java recording steps](any-suite.md#recording-a-java-or-kotlin-suite).
Set `LESSTESTS_SOURCES=1` on the printed Maven or Gradle command. Join, reduce
and export with `daily` as above. Point tests directly at a clean API. Use
one module and test task at a time. For example, choose one of these commands.

```bash
lesstests daily-jvm --runner junit --plan daily.json -- mvn test
lesstests daily-jvm --runner testng --plan daily.json -- ./gradlew test
```

Either framework works with either build tool. The command builds a temporary
listener using the local jars or `--classpath`. It filters exact `Class#method`
ids at discovery. New and renamed methods run. The build must report a passing
result for each covering method or the command fails. Use serial tests and
disable retries. JUnit containers such as test factories stay in the run.

The listener hashes the compiled class the runner can read. This works for
Java and Kotlin without guessing the source path. A change to that class
brings back all its methods. Use the same build tool, JDK and compiler settings
as the recording. A change to any of them can change the bytes. Code in other
classes, including base classes, and new data from an external provider can
escape the check. Run the full suite when these change.

### Limits

Only passing tests with requests and with every recorded item covered can
be left out, even with a percentage budget. Matching traffic does not prove
matching assertions. A file hash misses changes in helpers, fixtures, external
parameter data with the same ids and the API itself. Run the full suite after
such changes. Record again then and periodically, review the new plan and
replace the old one only after both runs pass.
