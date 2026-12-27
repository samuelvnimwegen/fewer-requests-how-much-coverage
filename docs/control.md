# Record a suite in any language

For Rust, [run a Cargo integration test target](rust.md) without adding callbacks to the tests.

Start a fresh run. Use the two local addresses printed by `watch`. The examples use
7700 for the API proxy and 7702 for marks. Use `0` for either free port.

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

POST the same unique test id as a UTF-8 body with a content length to `/start`
before setup and to `/passed`, `/failed` or `/skipped` after cleanup. Wait for 204
each time. Use one line without surrounding spaces. Only use a trusted machine.
Any local process can call the control port on 127.0.0.1. Use no other marks plugin.

To detect a runner that stops between tests, POST an empty body to `/begin`
before the first test and to `/done` after the last outcome. Wait for 204 on
each call. Send `/done` only when every selected test finished, even if some
failed. Never send it from cleanup that also runs on interruption. Without
`/done`, watch and join reject a run that sent `/begin`. Existing callers
that send only test marks still work, but cannot detect a missing last test.

For Karate, [record one scenario at a time](karate.md).

Run serially with retries off. Duplicate ids, overlapping tests and missing ends
invalidate the run. Stop on any callback error. Wait for all work before ending
a test. A request first seen during the next test cannot be distinguished from
that test's own work. A late **answer** stays with the original test.

The proxy times requests and marks on one monotonic clock. No runner clock or
time zone is needed. A JUnit report may give only durations. Go JSON event times
may describe output received later. Neither reliably locates every request.
A header could separate parallel tests but needs changes to every client and
misses outcomes and tests without requests.

For Hurl, [keep every capture chain in one file](hurl.md).

## Shell and curl (run)

Save as `suite.sh`. This small suite checks two endpoints and also writes the
JUnit XML that [repair](commands.md#repair) reads.

```sh
set -eu
report=$1
status=0
shift
mark() {
    if [ -n "${CONTROL:-}" ]; then
        curl -fsS --data-raw "$id" "$CONTROL/$1"
    fi
}
id='' mark begin
echo '<testsuite>' > "$report"
for id do
    case "$id" in
        Api#pets|Api#owners) name=${id#Api#} ;;
        *) exit 2 ;;
    esac
    mark start
    if curl -fsS "$API/$name" > /dev/null; then
        mark passed
        result=''
    else
        mark failed
        status=1
        result='<failure/>'
    fi
    printf '<testcase classname="Api" name="%s">%s</testcase>\n' "$name" "$result" >> "$report"
done
echo '</testsuite>' >> "$report"
id='' mark done
exit "$status"
```

```sh
CONTROL=http://127.0.0.1:7702 API=http://127.0.0.1:7700 sh suite.sh full.xml Api#pets Api#owners
# Stop watch with Ctrl+C, then join and pick.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
API=http://127.0.0.1:7701 lesstests repair --order pick/order.txt --kept pick/cover.txt \
    --out checked --ids junit --run 'sh suite.sh {report} {tests}'
```

The wrapper gets the quoted ids in order. Use `{file}` for a longer list.

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job. The ids of this script hold no spaces.

```sh
API=http://127.0.0.1:7701 sh suite.sh report.xml $(cat checked/repaired.txt)
```

Map each `Class#name` to exactly one matching XML case. Reset state with
`--before` if needed.

## Go (run with Go 1.26.12)

Use one package. From its folder, copy the hook once, using the package name
at the top of your test file. Run Python in the environment with lesstests.

```sh
python -m lesstests.suite.go --install pets
```

This creates `lesstests_test.go`. Put `defer lessTests(t)()` before setup in each
test that makes calls. For table tests put it inside each `t.Run` callback,
leaving the parent unmarked. Keep the final parentheses. The hook starts
immediately, catches and rethrows a panic in the test body and marks the outcome
after later `t.Cleanup` functions. It does nothing in a normal run.
Use an installed Go 1.18 or newer. The `go` line in `go.mod` can be older.

```go
func TestPets(t *testing.T) {
    defer lessTests(t)()
    r, err := http.Get(os.Getenv("API") + "/pets")
    if err != nil { t.Fatal(err) }
    defer r.Body.Close()
    if r.StatusCode != 200 { t.Error(r.Status) }
}
```

Import `net/http`, `os` and `testing`. Start `watch` as above. Leave `TestMain`
and parent fixtures outside the marks. Their requests have no owner. Disable
`t.Parallel()` for repeatable order. If you keep it, call it before the hook.
Even with one worker, Go can change the order when tests are dropped.

```sh
API=http://127.0.0.1:7700 LESSTESTS_CONTROL_PORT=7702 go test -count=1 -parallel=1 -shuffle=off .
# Stop watch after the run. Discard a run that crashed or had a callback error.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
API=http://127.0.0.1:7701 lesstests repair --order pick/order.txt --kept pick/cover.txt \
    --out checked --ids junit --run 'python -m lesstests.suite.go --file {file} --report {report}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
API=http://127.0.0.1:7701 python -m lesstests.suite.go --file checked/repaired.txt --report report.xml
```

The ids are `go#` followed by `t.Name()`. Keep names and table order stable.
Tests with the same title are told apart by their number, so record again after adding or moving one.
The wrapper anchors each part of the `-run` pattern. Go can also match siblings
with slashes in their names, so the hook checks membership before each body.
The wrapper refuses a different list or order. It reads outcomes from
`go test -json`. Its start events can be timestamped after the API received
the request, so only the synchronous hook determines ownership.

### Go handlers without a network server

When a test calls `ServeHTTP` with `httptest.NewRecorder()`, skip the proxy and
control port. Install the same Go hook as above. Put `defer lessTests(t)()`
once at the start of each leaf test. In the request helper, replace
`handler.ServeHTTP(w, req)` with `lessTestsServeHTTP(t, handler, w, req)`.
The hook marks the test once, while the wrapper records each request.

```go
func TestPet(t *testing.T) {
    defer lessTests(t)()
    checkPet(t, "/pets")
    checkPet(t, "/pets/1")
}

func checkPet(t *testing.T, path string) {
    t.Helper()
    w := httptest.NewRecorder()
    req := httptest.NewRequest("GET", path, nil)
    lessTestsServeHTTP(t, handler, w, req)
    if w.Code != 200 { t.Error(w.Code) }
}
```

Use the handler your test already has. Import `net/http/httptest` and `testing`.
If the helper is in an imported support package, install a second copy of the hook
there and rename that copy to `lesstests.go`. Go excludes files ending in
`_test.go` from imports. Run the following in the package containing the tests.

```sh
lesstests auto --runner go --out run --repair
```

This records, picks and checks in one go. You can also take the steps by hand.

```sh
python -m lesstests.suite.go --record run/suite.jsonl
```

This records the whole package. Check the printed test count before you reduce.
Adding a filter such as `--run '^TestPet'` to the recording command leaves out
every test whose name does not match. Repair only sees the recorded tests.

```sh
lesstests reduce --recording run/suite.jsonl --out pick &&
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked \
    --ids junit --run 'python -m lesstests.suite.go --file {file} --report {report}'
```

For the finished list, use the command of the part above without `API`.

A failed Go replay writes its JUnit report before exiting with code 1.
Repair reads that report to find the failed tests.
A panic ends the whole Go process. The tests after it count as failed, so repair
can look for a dropped test that prevented the panic.
A test table in a `map` runs its subtests in a new order every time. The check accepts
that order and prints a line about it. All other tests must keep the order of the list.

Mark all selected leaf tests and wrap every dispatch you want counted.
The hook uses the full test name, including subtests.
If a handler panics, the hook counts a request without an answer. Your test can
still recover the original panic. Update an installed hook to get this count.
The command checks the final Go results and refuses failed runs, missing marks,
`t.Parallel` and an existing destination. Use serial calls and a fresh recorder
per request. Recording buffers the upload before calling the handler, so use
finite bodies and avoid streaming tests. The file contains URLs and bodies.
Keep it private. Headers are left out.

Even with `-parallel=1`, paused parents can resume in a different order.
For a serial run add `--serial` to **every** Python command, including the one
inside `repair`. The launcher prints counts by file. A temporary Go overlay
omits lines containing only `name.Parallel()` in the package's `*_test.go`
files. To include a shared helper, use `--serial ../tests/api.go` in each
command. The original files stay untouched. Check that those methods only
control scheduling. This changes the run and can hide concurrency bugs.
Other forms, such as a call with a trailing comment, still cause a refusal
if Go pauses a test.

## ASP.NET Core with WebApplicationFactory

Use the [in memory client](dotnet.md) with the factory. For a separate server, follow the xUnit example below.

## .NET and xUnit (run with .NET SDK 10.0.405 and xUnit 2.9.3)

In one xUnit test project add this file and run `dotnet test`. Use the assembly
attribute only once. Include any setup and cleanup inside the marked block.
A skipped fact whose body never runs leaves no mark. Keep the namespace in the
id for `--ids junit`. I checked the report names with JunitXml.TestLogger 8.1.0.

```csharp
using System.Net;
using System.Net.Http;
using System.Threading.Tasks;
using Xunit;
[assembly: CollectionBehavior(DisableTestParallelization = true)]

namespace Pets;

public class Api {
    [Fact]
    public async Task Pets() {
        using var client = new HttpClient();
        async Task Mark(string step) {
            using var id = new StringContent("Pets.Api#Pets");
            using var result = await client.PostAsync("http://127.0.0.1:7702/" + step, id);
            Assert.Equal(HttpStatusCode.NoContent, result.StatusCode);
        }
        await Mark("start");
        var outcome = "failed";
        try {
            using var r = await client.GetAsync("http://127.0.0.1:7700/pets");
            Assert.Equal(HttpStatusCode.OK, r.StatusCode);
            outcome = "passed";
        } finally {
            await Mark(outcome);
        }
    }
}
```
