# Upgrading from lesstests 1.0.0

Every command and option of 1.0.0 still exists. A few old habits [no longer work](#what-no-longer-works).

This walkthrough uses [the counter example](../examples/test_counter.py) with a 1.0.0 recording in `run/suite.jsonl` and its original pick in `pick/cover.txt`. Start in your test folder with the old virtual environment active. Keep `run/`, `pick/` and `checked/` private. Use fresh output folders below.

## 1. Install the wheel

[Build the new wheel](quick-start.md#install) and put only that wheel in `dist/`. Look for `auto` and `daily` in the help.

```sh
uv pip install --reinstall-package lesstests ./dist/lesstests-*.whl
lesstests --help
```

The tool itself still needs Python 3.12 or newer. If you use its plugin folder in the environment of your suite, Python 3.10 is enough there.

## 2. Compare the picks

Old logs cannot prove the run finished. Record again and go to step 4 if one of these is true.

* The run stopped early or tests were retried.
* The request count differs from the log of your server.
* `join` counted requests with no answer.

```sh
lesstests reduce --recording run/suite.jsonl --out new-pick --report
diff -u pick/cover.txt new-pick/cover.txt
```

No output means the lists are the same. Otherwise `diff` prints the changes and exits 1. The [changelog](../CHANGELOG.md) says why a list can change. Read `new-pick/report.md` before you switch.

## 3. Check the pick

The counter resets itself. For a persistent API, add a reset command with `--before`.

```sh
lesstests repair --order new-pick/order.txt --kept new-pick/cover.txt --out new-checked \
    --run 'python -m pytest -q {tests} --junitxml={report}' &&
    cat new-checked/repaired.txt
```

Use the list only on exit code 0. A red or unfinished check now gives exit code 1. The logs are in `new-checked/runs/`.

## 4. Record again for daily runs

Version 1.0.0 had no daily plans, so you need a new recording.

For the counter, copy the new [test_counter.py](../examples/test_counter.py) over your old one first. The old file always uses port 8765 and does not read `COUNTER_PORT`. For your own server, use its port and your test command. Recording with source hashes lets the daily run detect edits.

```sh
export COUNTER_PORT=$(python -c 'import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])')
LESSTESTS_SOURCES=1 lesstests auto --upstream "$COUNTER_PORT" --out fresh --repair -- python -m pytest -q test_counter.py &&
lesstests daily --run fresh --kept fresh/checked/repaired.txt --out daily.json &&
lesstests daily --check daily.json &&
python -m pytest -q test_counter.py -p lesstests.suite.plugin --lesstests-daily daily.json
```

Three counter tests run and one stays out. Run the full suite regularly. A pick can miss bugs.

## What no longer works

| With 1.0.0 | Now | What to do |
|---|---|---|
| `repair` gives exit code 0 for a red list | Exit code 1 | Use `&&` and read the list only on success |
| The `--run` command may fail while all tests pass | `repair` runs the list once more and then stops | Turn off coverage limits and similar checks for this command |
| The `--run` command may also run tests outside the list | `repair` stops and names one | Remove a path or filter that adds tests, such as a path in `addopts` |
| A test that passes only on a retry is green in `repair` | It is red with every runner, unless the recording shows a retry too | Record again if the test is flaky by itself |
| `repair --max-runs` lower than `--repeats` runs once and then stops | It stops before the first run | Use at least the number of `--repeats` |
| `reduce` gives exit code 0 when no passing test has a request | Exit code 1 | Check the proxy address and the test marks |
| `--budgets 50 50` or `cover cover` works | Exit code 2 | Name each budget once |
| A recording can list a test twice or hold invalid base64 | Exit code 2 | Fix the program that writes the file |
| `join` accepts a pytest run that stopped early, for example with `-x` | Exit code 2 | Record the full suite in a fresh folder |
| A second `watch` in the same folder leaves `suite.jsonl` there | It moves to a `previous-*` folder | Run `join` again after each recording |
| Lists of other budgets stay in the `--out` folder of `reduce` | They are removed | Use a new folder for each pick |
| `cover.txt` may be a symbolic link | The link becomes a file | Copy the list after `reduce` |
| `unowned` in `suite.jsonl` is always a number | It can be a text when `incomplete_requests` is there | Read `unowned_count` in that case |
| `repair` ends with a sentence that says if the list is green | It ends with a summary of the runs | Use the exit code or `green` in `repair.json` |
| `select` leaves a folder per suite in `selection/logs/` | A `*.tar.gz` file per suite | Unpack it before you read the logs |

## If you used a build after 1.0.0

Record your suite again. Some builds could miss a request or give it to the wrong test.

New recordings of Behave, Karate and RSpec put the title of a test in its id, such as `behave/features/pets.feature#4 Add a pet`. When an edit moves another test to that place, the check of the pick stops. Old lists without titles still work by place and do not have this check.

* A `--keep` file with the old ids is refused as `unknown test` after a new recording. Copy the new ids from `order.txt`.
* A title can hold a `#`. If you use `--scope '^(.*)#'`, change it to `--scope '^([^#]*)#'`.
* After the new recording, make each [daily plan](daily.md) again. An older plan misses files that count now, and it can bring back every test. An older plan for Jest, Vitest or Mocha always runs every test, and the output says so. For Java it does so if your project has a file that counts only now. A new plan from an old recording does not help.
* A list for Jest, Mocha or `node:test` that leaves a client connection open, such as one to a database, no longer counts as green. Run `repair` again. It looks for the test that closes the connection, so the list can grow.
* If you copied the GitHub Actions example, write `--lesstests-daily="$plan"` with the `=`. With a space every test can run and nothing is left out. That costs time and hides no bug.
* With Jest and Vitest, `--file` now loads only the test files of the list. A test that needs something from another file while it loads can turn red. Run `repair` again. It looks for a test of that file and adds it to the list.
* An old recording with retried JUnit tests can give a larger pick, since it does not say which data row sent a request. Record again, with the rows of a test one after another.
* With `watch --in-process` and Maven, copy the printed command again. It now keeps the JVM options of your pom.
* Remove the old `LessTests.cs` and [install it again](dotnet.md) to record .NET clients that a helper builds with its own handlers.
