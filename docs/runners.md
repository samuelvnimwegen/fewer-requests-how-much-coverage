# Test runners

Two things are needed. The tests send their requests to the URL in the environment variable `LESSTESTS_PROXY`, which is only set during a run of `lesstests`, and a small hook tells `lesstests` when a test starts and ends. The hooks do nothing in a normal run.

A suite that calls the app inside its own process, without a real server, has no traffic to record. Start the app on a port first.

Tests have to run one at a time, because otherwise nobody knows which test sent a request.

## pytest

Nothing to install. The hook loads by itself. With `pytest-xdist`, add `-n 0`.

```bash
lesstests auto --upstream 127.0.0.1:8000 --out run -- python -m pytest -q
```

Fixtures belong to the test that needs them first. With pytest 8.2 or newer, run `python -m pytest @run/repaired.txt` from the pytest root folder.

## The hook files

The other hooks are in this folder.

```bash
HOOKS=$(python -c "from lesstests.running.suite_runner import SuiteRunner; print(SuiteRunner.HOOKS)")
```

## TestNG and JUnit 5 or 6

Copy one file into the project and register it. The build file stays the same.

```bash
services=src/test/resources/META-INF/services
mkdir -p "$services"

# TestNG
cp "$HOOKS/LesstestsTestNg.java" src/test/java/
echo LesstestsTestNg > "$services/org.testng.ITestNGListener"

# JUnit
cp "$HOOKS/LesstestsJUnit.java" src/test/java/
echo LesstestsJUnit | tee "$services/org.junit.platform.launcher.TestExecutionListener" \
  "$services/org.junit.platform.launcher.PostDiscoveryFilter"
```

JUnit also needs `junit-platform-launcher` as a test dependency. Then record with Maven. This is a real example, where the suite always calls port 8081:

```bash
lesstests auto --upstream 127.0.0.1:8082 --port 8081 --openapi petstore.json --out run \
  --reset 'docker restart -t 0 petstore && for i in $(seq 300); do
    curl -fso /dev/null http://127.0.0.1:8082/v2/swagger.json && exit; sleep 0.1; done; exit 1' \
  -- mvn -q test
```

All data rows of one method count as one test. A reset also removes what `@BeforeClass` or `@BeforeAll` put in the API, so let the reset command add that data again.

Run the finished list with `mvn test "-Dtest=$(paste -sd, run/repaired.txt)"`.

## Jest, Mocha and Vitest

```bash
lesstests auto --upstream 127.0.0.1:3000 --out run -- npx jest --runInBand --setupFilesAfterEnv="$HOOKS/lesstests.cjs"
lesstests auto --upstream 127.0.0.1:3000 --out run -- npx mocha --require "$HOOKS/lesstests.cjs" "tests/**/*.test.js"
```

Vitest has no option for a setup file on the command line. Add `setupFiles: process.env.LESSTESTS_HOOK ?? []` to the `test` block of its config, then:

```bash
export LESSTESTS_HOOK="$HOOKS/lesstests.cjs"
lesstests auto --upstream 127.0.0.1:3000 --out run -- npx vitest run --no-file-parallelism
```

Run the finished list with the same command, without `lesstests`, and with `LESSTESTS_ONLY=run/repaired.txt` in front.

## Any other runner

`lesstests` sets `LESSTESTS_CONTROL` to a local URL. Call it around every test, without a timeout, since the API reset runs inside the first call.

```text
POST /start     the test name as the body
POST /passed    the same name, or /failed or /skipped
```

An answer other than 204 has a reason in its body and the run has to stop. When `LESSTESTS_ONLY` is set, it is the path of a file with one test name per line, and only those tests may run.
