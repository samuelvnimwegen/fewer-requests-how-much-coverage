# Record a Rust integration test target

Use one Cargo package and one integration target with the standard Rust test
harness. The tests must call a real HTTP port. For axum tests that call the app
with Tower `oneshot`, see [axum without a port](#axum-without-a-port). For Actix
`test::call_service`, see [Actix Web without a port](#actix-web-without-a-port).
Calls through the Rocket local client cannot be recorded.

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
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
API=http://127.0.0.1:7701 python -m lesstests.suite.rust --test api --file checked/repaired.txt --report report.xml
```

An id like `rust.api#pets::create` names the target and the full test name.
Repair runs the listed names in file order. The helper rejects unknown or
duplicate ids and writes JUnit XML only after every selected test finishes.

## axum without a port

This needs axum 0.7 or newer. Copy the recording layer with
`python -m lesstests.suite.rust --install src/lesstests.rs`. Declare it with
`#[cfg(test)] mod lesstests;` and add it as the last layer of the app in the tests.
When the tests share one `app()`, this function in the test module is enough. The
tests then call it instead of the original.

```rust
fn app() -> Router {
    super::app().layer(axum::middleware::from_fn(crate::lesstests::record))
}
```

Choose the target with `--lib`, `--bin NAME` or `--test NAME`. No proxy is needed.

```sh
python -m lesstests.suite.rust --lib --record run/suite.jsonl
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'python -m lesstests.suite.rust --lib --file {file} --report {report}'
python -m lesstests.suite.rust --lib --file checked/repaired.txt --report report.xml
```

Only apps with the layer record requests. If the last line counts passing tests with no
recorded request, look there for an app without the layer. The layer reads both bodies into memory while
recording, so avoid endless streams. A handler that panics leaves a request without
an answer. Outside a recording the layer passes each request on unchanged.

## Actix Web without a port

This needs actix-web 4.9 or newer. Copy the layer with
`python -m lesstests.suite.rust --install src/lesstests.rs --actix` and declare it as above.
Add it as the last `wrap` of the app in the tests or in the helper that builds it.
The commands for recording and repair are the same as for axum.

```rust
let app = test::init_service(
    App::new().configure(routes).wrap(actix_web::middleware::from_fn(crate::lesstests::record)),
).await;
```

This records `test::call_service`, `test::call_and_read_body`, `test::try_call_service` and
the JSON helper. If a middleware returns an error, the recording holds the answer a real
server would send. The answer has a boxed body, so a helper that names the exact body
type must use `impl MessageBody` instead. A streamed answer reaches the test in one piece
during a recording.
