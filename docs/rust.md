# Record a Rust integration test target

Use one Cargo package and one integration target with the standard Rust test
harness. The tests must call a real HTTP port. Calls such as Tower `oneshot`
or Actix `test::call_service` stay inside the process and never reach the proxy.

Run from the package folder. Here `tests/api.rs` reads its base URL from
`API`. Replace `api` and `API` with the target and setting your tests use.
Start the API on 7701. If each test starts its own server, bind that server
to the same known port each time and send the client to the proxy during
recording. Check that the port is free between tests.

In the first terminal, start the proxy and its [local control port](control.md).

```sh
lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out run --control 7702
```

In the second terminal, use Python with lesstests installed and Cargo on PATH.

```sh
API=http://127.0.0.1:7700 python -m lesstests.suite.rust --test api --control 7702
```

The helper builds the target with `cargo test --no-run` and lists its tests.
It starts one process per name with `--exact` and `--test-threads=1`. It waits
for the start mark before launching the process and sends the outcome after
the process exits. Keep other callers off the proxy. Finish background work
within the test. Process memory is fresh for each test, so a suite that
shares static state can behave differently.

An ordinary test failure gives exit code 1 after the other tests finish.
Ignored tests count as skipped. If a process crashes or the name, result
counts and exit code disagree, discard the run. Keep the default output
capture. Custom harnesses, nextest and Cargo target runners are outside this recipe.

Stop `watch` with Ctrl+C. Check the request count after joining. For repair,
point the tests back at the API. Use [`--before`](commands.md#repair) to
reset persistent state before each run if needed.

```sh
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
API=http://127.0.0.1:7701 lesstests repair --order pick/order.txt --kept pick/cover.txt \
  --out checked --ids junit --run 'python -m lesstests.suite.rust --test api --file {file} --report {report}'
cat checked/repaired.txt
```

An id like `rust.api#pets::create` names the target and the full test name.
Repair runs the listed names in file order. The helper rejects unknown or
duplicate ids and writes JUnit XML only after every selected test finishes.
