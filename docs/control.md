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

To detect a runner that stops between tests, POST an empty body to `/begin`
before the first test and to `/done` after the last outcome. Wait for 204 on
each call. Send `/done` only when every selected test finished, even if some
failed. Never send it from cleanup that also runs on interruption. Without
`/done`, watch and join reject a run that sent `/begin`. Existing callers
that send only test marks still work, but cannot detect a missing last test.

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
