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
shift
mark() {
    if [ -n "${CONTROL:-}" ]; then
        curl -fsS --data-raw "$id" "$CONTROL/$1"
    fi
}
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
        result='<failure/>'
    fi
    printf '<testcase classname="Api" name="%s">%s</testcase>\n' "$name" "$result" >> "$report"
done
echo '</testsuite>' >> "$report"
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

The ids are `go#` followed by `t.Name()`. Keep names and table order stable.
The wrapper anchors each part of the `-run` pattern. Go can also match siblings
with slashes in their names, so the hook checks membership before each body.
The wrapper refuses a different list or order. It reads outcomes from
`go test -json`. Its start events can be timestamped after the API received
the request, so only the synchronous hook determines ownership.

### Go handlers without a network server

When a test calls `ServeHTTP` with `httptest.NewRecorder()`, skip the proxy and
control port. Install the same Go hook as above. Keep `defer lessTests(t)()`
at the start of each leaf test. Replace `handler.ServeHTTP(w, req)` with
`lessTestsServeHTTP(t, handler, w, req)`. You can do both in a shared helper.

```go
func TestPet(t *testing.T) {
    defer lessTests(t)()
    w := httptest.NewRecorder()
    req := httptest.NewRequest("GET", "/pets/1", nil)
    lessTestsServeHTTP(t, handler, w, req)
    if w.Code != 200 { t.Error(w.Code) }
}
```

Use the handler your test already has. Import `net/http/httptest` and `testing`.
If the shared helper is in an imported test support package, install the hook
there and rename the new file to `lesstests.go`. Go excludes files ending in
`_test.go` from imports. Run the following in the package containing the tests.

```sh
python -m lesstests.suite.go --record run/suite.jsonl --run '^TestPet'
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked \
    --ids junit --run 'python -m lesstests.suite.go --file {file} --report {report}'
```

Omit `--run` to run the package. Mark all selected leaf tests and wrap every
dispatch you want counted. The hook uses the full test name, including subtests.
The command checks the final Go results and refuses failed runs, missing marks,
`t.Parallel` and an existing destination. Use serial calls and a fresh recorder
per request. Recording buffers the upload before calling the handler, so use
finite bodies and avoid streaming tests. The file contains URLs and bodies.
Keep it private. Headers are left out.

Even with `-parallel=1`, paused parents can resume in a different order.
For a serial run add `--serial` to **both** Python commands, including the one
inside `repair`. The launcher prints counts by file. A temporary Go overlay
omits lines containing only `name.Parallel()` in the package's `*_test.go`
files. To include a shared helper, use `--serial ../tests/api.go` in both
commands. The original files stay untouched. Check that those methods only
control scheduling. This changes the run and can hide concurrency bugs.
Other forms, such as a call with a trailing comment, still cause a refusal
if Go pauses a test.

## ASP.NET Core with WebApplicationFactory

The factory can call the API in memory. In one xUnit test project with VSTest,
run these commands from the project folder. Use Python with lesstests installed.

```sh
dotnet restore
python -m lesstests.suite.dotnet --install
```

This adds `LessTests.cs` to the tests. For xUnit v3 put `#define XUNIT_V3`
on its first line. Keep only one assembly attribute that disables parallel tests.
Replace `factory.CreateClient()` in the tests or their shared helper with
`LessTests.MarkAttribute.Client(factory)`. Leave the API alone.
Use the default factory client with ordinary buffered HTTP bodies. The handler
reads both bodies into memory. Avoid streaming and custom handler chains.

```sh
python -m lesstests.suite.dotnet --record run
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'python -m lesstests.suite.dotnet --file {file} --report {report}'
```

Use a new folder. To record part of the project, add a VSTest filter such as
`--filter FullyQualifiedName~Conduit.IntegrationTests.ApiTests`. Wait for every
call in its test method. Calls from constructors and fixture cleanup are outside
the marks. Overlapping tests and inconsistent TRX results stop the recording.
Only clients you changed record calls. Keep the files private.

One id covers every row of a theory. A failure in any row excludes the method.
Skipped cases leave no mark. Use ordinary namespace, class and method names.
Repair checks which methods ran. xUnit chooses their order. The client runs
without the recorder during repair.

I ran .NET SDK 10.0.405 with xUnit 2.9.3 and xunit.runner.visualstudio 4.0.1.
For the v3 hook I ran .NET SDK 11.0.101 with xunit.v3.mtp-off 4.0.4 and
xunit.runner.visualstudio 4.0.2. The parallelism attribute depends on the
xUnit version. I did not check older v3 releases.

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
