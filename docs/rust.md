# Record a Rust integration test target

Use one Cargo package and one integration target with the standard Rust test
harness. The tests must call a real HTTP port. Calls such as Tower `oneshot`
or Actix `test::call_service` stay inside the process and never reach the proxy.

Run from the package folder. Here `tests/api.rs` reads its base URL from
`API`. Replace `api` and `API` with the target and setting your tests use.
If you can set that address, [one `auto` command](commands.md#suite-wrappers) can replace the steps below.
For a fixed address, start the API on 7701. For a changing port, use the
alternative commands below.

In the first terminal, start the proxy and its [local control port](control.md).

```sh
lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out run --control 7702
```

In the second terminal, use Python with lesstests installed and Cargo on PATH.

```sh
API=http://127.0.0.1:7700 python -m lesstests.suite.rust --test api --control 7702
```

## When each test starts its own server on a free port

Use a version of `watch` with `--upstream any-local` and a reqwest client
with system proxy support. This worked without test edits on the
[Wiremock header tests](https://github.com/LukeMathWalker/wiremock-rs/blob/6b193047bf/tests/request_header_matching.rs).
Use one trusted machine. The proxy accepts plain HTTP to any loopback port
and treats all ports as one API. Fetch dependencies before setting the proxy.

```sh
# First terminal
lesstests watch --listen 7700 --upstream any-local --out run --control 7702
# Second terminal
cargo test --test api --no-run
CARGO_NET_OFFLINE=true HTTP_PROXY=http://127.0.0.1:7700 http_proxy=http://127.0.0.1:7700 no_proxy= NO_PROXY= \
  python -m lesstests.suite.rust --test api --control 7702
```

For Wiremock, replace `api` with `request_header_matching` throughout.
Leave out `API=...` and the proxy settings for direct repair.
The tests cover different request headers. A recording omits headers, so
even a green pick can miss some of those checks.

## Check the run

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
I checked Rust 1.70 and 1.101.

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
