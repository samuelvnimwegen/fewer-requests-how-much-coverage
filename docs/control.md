# Record a suite in any language

Start a fresh run. Use the two local addresses printed by `watch`. The examples use
7700 for the API proxy and 7702 for marks. Use `0` for either free port.

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

POST the same unique test id as a UTF-8 body with a content length to `/start`
before setup and to `/passed`, `/failed` or `/skipped` after cleanup. Wait for 204
each time. Use one line without surrounding spaces. Only use a trusted machine.
Any local process can call the control port on 127.0.0.1. Use no other marks plugin.

Run serially with retries off. Duplicate ids, overlapping tests and missing ends
invalidate the run. Stop on any callback error. Wait for all work before ending
a test. A request first seen during the next test cannot be distinguished from
that test's own work. A late **answer** stays with the original test.

The proxy times requests and marks on one monotonic clock. No runner clock or
time zone is needed. A JUnit report may give only durations. Go JSON event times
may describe output received later. Neither reliably locates every request.
A header could separate parallel tests but needs changes to every client and
misses outcomes and tests without requests.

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

## Go (not run)

Put this in `pets_test.go` in package `pets`. Run `go test -count=1 -parallel=1 .`
in one package. Avoid parallel tests and give each case its own id.

```go
package pets

import (
    "net/http"
    "strings"
    "testing"
)

func TestPets(t *testing.T) {
    mark := func(event string) {
        r, err := http.Post("http://127.0.0.1:7702/"+event, "text/plain", strings.NewReader(t.Name()))
        if err != nil { t.Fatal(err) }
        defer r.Body.Close()
        if r.StatusCode != 204 { t.Fatal(r.Status) }
    }
    mark("start")
    t.Cleanup(func() {
        switch {
        case t.Failed(): mark("failed")
        case t.Skipped(): mark("skipped")
        default: mark("passed")
        }
    })
    r, err := http.Get("http://127.0.0.1:7700/pets")
    if err != nil { t.Fatal(err) }
    defer r.Body.Close()
    if r.StatusCode != 200 { t.Error(r.Status) }
}
```

## .NET and xUnit (not run)

In one xUnit test project add this file and run `dotnet test`. Use the assembly
attribute only once. Include any setup and cleanup inside the marked block.

```csharp
using System.Net;
using System.Net.Http;
using System.Threading.Tasks;
using Xunit;
[assembly: CollectionBehavior(DisableTestParallelization = true)]

public class Api {
    [Fact]
    public async Task Pets() {
        using var client = new HttpClient();
        async Task Mark(string step) {
            using var id = new StringContent("Api#Pets");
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
