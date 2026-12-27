# REST test tools

Use the runner that owns the test names. For Python this is pytest. For PactumJS
and Frisby it is Mocha or Jest. For the other three tools below, run one file
at a time through the [control port](control.md).

[Install lesstests](quick-start.md#install) and the project dependencies first.
Run from the test project root. Set `PORT` to the port of a clean local HTTP API.
These examples use independent reads. For stateful suites, [reset the API](commands.md#auto)
between runs. Use a fresh output folder for each recording and [keep it private](any-suite.md#keep-the-run-private).

```sh
export API="http://127.0.0.1:$PORT"
export CI=1 NO_COLOR=1
```

## Pytest

Tested with Python 3.13 and pytest 9.2.0. Keep the tests under `tests/` and have
clients read `API`. During recording `auto` sets it to the proxy URL.
The repair runs go directly to the real API.

* [Tavern](https://tavern.readthedocs.io/en/stable/examples/) 4.0.3 used files like
  `tests/test_post.tavern.yaml` with `url: "{tavern.env_vars.API}/posts/1"`.
  One YAML test can contain several stages.
* [pytest-bdd](https://github.com/jithinjosejacob/pytest-bdd/blob/e93d491b32d3b4abe4eae21c0600a0a7ffab86a9/tests/features/service.feature)
  9.0.1 collected one test per example row. The step read `os.environ["API"]`.
  Check the pick before dropping examples. Different search terms can cover the same traffic items.

```sh
LESSTESTS_SOURCES=1 lesstests auto --upstream "$PORT" --url-env API --out run --repair -- python -m pytest tests
```

### Generated requests

**A green repair does not prove that the smaller suite checks the same things as the original run.**
A pick keeps whole pytest cases. Each case can generate different requests every time it runs.
The pick describes the examples sent during recording. Repair runs the tests again.
Daily checks test file hashes and covering ids. It cannot freeze the generator, its inputs or a remote schema.

For [Hypothesis](https://hypothesis.readthedocs.io/en/latest/quickstart.html) 6.179.0, the example used
an integer strategy with `@settings(max_examples=6, database=None, deadline=None, derandomize=False)`.
Without a seed, both repairs passed with different inputs. With the following seed,
two complete recordings matched byte for byte. Export the option for daily runs too.

```sh
export PYTEST_ADDOPTS=--hypothesis-seed=42
LESSTESTS_SOURCES=1 lesstests auto --upstream "$PORT" --url-env API --out run --repair -- python -m pytest tests
```

For [Schemathesis](https://schemathesis.readthedocs.io/en/latest/tutorials/pytest/) 4.36.5,
that seed alone still gave different requests. In a separate shell without the seed,
the following settings produced two identical full recordings. The example API
supported positive examples only. Keep negative testing in your full suite.

```python
import os
import schemathesis
from hypothesis import settings

schema = schemathesis.openapi.from_url(os.environ["API"] + "/openapi.json")
schema.config.generation.update(modes=[schemathesis.GenerationMode.POSITIVE])

@schema.parametrize()
@settings(max_examples=6, deadline=None, derandomize=True, database=None)
def test_booking(case):
    case.call_and_validate()
```

Use a build with the optional `lesstests_select` plugin in the pytest environment.
Here pytest could collect an id like `test_booking[GET /rooms]` but could not
select it from the command line. The plugin collects the original suite and
selects exact ids in the requested order. Fetching the schema during collection
counts as a request outside the tests.

```sh
LESSTESTS_SOURCES=1 lesstests auto --upstream "$PORT" --url-env API --out run \
  --repair 'python -m pytest tests -p lesstests.suite.plugin.lesstests_select --lesstests-file {file} --junitxml={report}' \
  -- python -m pytest tests
```

[Run the finished list](commands.md#run-the-finished-list) with the same plugin.

```sh
API="http://127.0.0.1:$PORT" python -m pytest tests -p lesstests.suite.plugin.lesstests_select --lesstests-file run/checked/repaired.txt
```

Repeat the comparison after changing generator versions, strategies or the API.
Keep running the full suite with fresh examples to explore new inputs.

### Check the pytest pick on later runs

After a successful repair, use the same test environment, API and generator settings.
In the `tests` folder a change of a step helper or a YAML file brings the tests back.
A change of a `.feature` file goes unseen. Refresh the [daily plan](daily.md) after such an edit.

```sh
lesstests daily --run run --kept run/checked/repaired.txt --out run-daily.json
python -m pytest tests -p lesstests.suite.plugin --lesstests-daily run-daily.json
```

## PactumJS and Frisby

Tested with Node 22.23.5 and local runner packages. Both clients read `process.env.API`.
Choose the command for your runner. Tested with [PactumJS](https://pactumjs.github.io/introduction/test-style.html)
3.9.1 with Mocha 11.8.2 and [Frisby](https://docs.frisbyjs.com/) 2.2.0 with Jest 30.5.2.

```sh
LESSTESTS_SOURCES=1 lesstests auto --upstream "$PORT" --url-env API --out run --repair -- npx mocha tests/api.test.js
```

```sh
LESSTESTS_SOURCES=1 lesstests auto --upstream "$PORT" --url-env API --out run --repair -- npx jest tests/api.test.js
```

For [daily runs](javascript.md), set `RUNNER` to `mocha` or `jest` and use the same test path.

```sh
export JS=$(python -c 'from lesstests.suite.watch import Watch
print(Watch.plugin_folder() / "run.cjs")')
lesstests daily --run run --kept run/checked/repaired.txt --out run-daily.json
node "$JS" "$RUNNER" --daily run-daily.json -- tests/api.test.js
```

## One independent case per file

These launchers need the control port. The examples use three files named `first`, `second`
and `third` with the extensions below. Set `TOOL` in the test shell and keep it
set for repair. Install the matching CLI locally.

| TOOL | File example | Requirement |
| --- | --- | --- |
| `cucumber` | `features/first.feature` | [Cucumber JS](https://github.com/apickli/apickli) 13.3.0, one scenario with steps reading `process.env.API` |
| `httpyac` | `tests/first.http` | [httpYac](https://httpyac.github.io/guide/examples.html) 6.16.7, one request like `GET {{API}}/get` with `?? status == 200` |
| `stepci` | `tests/first.yml` | [Step CI](https://docs.stepci.com/guides/getting-started.html) 2.8.2, one test with one step using `url: ${{env.API}}/get` |

Save this as `suite.sh`. Adjust the allowed names for your own files.
The wrapper checks the native command and its summary before it marks a pass.
A failure, skip or changed summary format stops the run and leaves no complete report.
This recipe verifies a green list. It cannot diagnose red cases for repair.
Do not split dependent requests, shared setup or parallel workflows into separate files.

```sh
set -eu
report=$1
shift
mark() {
    if [ -n "${CONTROL:-}" ]; then
        curl -fsS --data-raw "$id" "$CONTROL/$1"
    fi
}
echo '<testsuite>' > "$report"
for id do
    case "$id" in
        Api#first|Api#second|Api#third) name=${id#Api#} ;;
        *) exit 2 ;;
    esac
    mark start
    case "$TOOL" in
        cucumber)
            output=$(npx cucumber-js "features/$name.feature" --format progress)
            printf '%s\n' "$output" | grep -Fx '1 scenario (1 passed)' ;;
        httpyac)
            output=$(npx httpyac send "tests/$name.http" --all --output short --var API="$API")
            printf '%s\n' "$output" | grep -Fx '1 requests processed (1 succeeded)' ;;
        stepci)
            output=$(npx stepci run "tests/$name.yml" --env API="$API")
            printf '%s\n' "$output" | grep -Fx 'Tests: 0 failed, 1 passed, 1 total'
            printf '%s\n' "$output" | grep -Fx 'Steps: 0 failed, 0 skipped, 1 passed, 1 total' ;;
        *) exit 2 ;;
    esac
    mark passed
    printf '<testcase classname="Api" name="%s"/>\n' "$name" >> "$report"
done
echo '</testsuite>' >> "$report"
```

In one terminal start the proxy and note both printed ports.

```sh
lesstests watch --listen 0 --upstream "$PORT" --out manual --control 0
```

In the test shell set `PROXY_PORT` and `CONTROL_PORT` to those numbers.
Use the real API URL from the top of the page outside the recording command.

```sh
export STEPCI_DISABLE_ANALYTICS=1
CONTROL="http://127.0.0.1:$CONTROL_PORT" API="http://127.0.0.1:$PROXY_PORT" \
  sh suite.sh full.xml Api#first Api#second Api#third
```

Stop the proxy with Ctrl+C after the suite finishes. In the test shell run the following.

```sh
lesstests join --run manual &&
lesstests reduce --recording manual/suite.jsonl --out manual/pick &&
lesstests repair --order manual/pick/order.txt --kept manual/pick/cover.txt \
  --out manual/checked --ids junit --run 'sh suite.sh {report} {tests}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
sh suite.sh report.xml $(cat manual/checked/repaired.txt)
```
