# Record Karate scenarios

I used the [Karate 1.4.1 standalone jar](https://github.com/karatelabs/karate/releases/tag/v1.4.1)
and JDK 21. On JDK 25 this Karate version hung before its first scenario, also
without lesstests. Karate 1.5.2 also works. The helper does not compile with Karate 2.
Put the jar in the current folder as `karate.jar`. Use a folder
of independent features, here called `features`. Keep the same files, input
data and directory for every run. Only run suites you trust. Keep logs private.

The helper runs one scenario at a time. Its id is the feature path, a `#`,
the line number of the scenario or static Examples row, its name and the
values of its row. When an edit moves another scenario to that line, the pick
stops. Record again after such an edit. Scenarios with the same name can still
change places unseen. Older lists without names keep working by line. A Background
and any feature called from the scenario stay with it. A JUnit factory
method can produce many scenarios, so a method name alone cannot pick one.

Use a separate API process. Read its port in `karate-config.js`, for example
with `var baseUrl = 'http://127.0.0.1:' + karate.properties['karate.port'];`
and return `{ baseUrl: baseUrl }`. Use `* url baseUrl` in your features.

## Record and pick

Compile the helper from your installed package. Start [watch](control.md).

```sh
javac -cp karate.jar -d . "$(python -c 'import pathlib, lesstests; print(pathlib.Path(lesstests.__file__).parent / "support/KarateCases.java")')"
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

In a second terminal in the same folder run the suite. Check the scenario
count against Karate's summary. If a callback fails, discard the run.

```sh
java -Dkarate.port=7700 -cp karate.jar:. KarateCases features 7702
# Stop watch with Ctrl+C after the run.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

## Check the pick

Replace the reset command with one that gives your API fresh test data.
The helper filters the same suite and checks that Karate ran exactly the
requested scenarios in order before writing the JUnit report.

```sh
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --before 'curl -fsS -X POST http://127.0.0.1:7701/reset' \
    --run 'java -Dkarate.port=7701 -cp karate.jar:. KarateCases features {file} {report}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
curl -fsS -X POST http://127.0.0.1:7701/reset &&
java -Dkarate.port=7701 -cp karate.jar:. KarateCases features checked/repaired.txt report.xml
```

Check `green` in `checked/repair.json`. A failed assertion fails its case.
An aborted scenario counts as skipped, even when Karate reports a pass.

Avoid `#` in file names, dynamic examples, retries, parallel execution,
and shared state from `callonce` or `karate.callSingle`. Keep HTTP calls
out of configuration and suite hooks. Configuration can run before the
selection hook even for scenarios that the helper leaves out.
