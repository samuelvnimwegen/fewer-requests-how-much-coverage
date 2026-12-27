# Record Phoenix ConnTest requests

ConnTest calls the endpoint in the test process. From the Mix project root,
use Python with lesstests installed and put Elixir and Mix on PATH.
In the shared ConnCase, add this line to the quote block in `using do`.

```elixir
if Code.ensure_loaded?(LessTests), do: apply(LessTests, :install, [__MODULE__])
```

After this, [one `auto` command](commands.md#suite-wrappers) can replace the steps below.
The Python helper loads the hook, which records every request sent through
`Phoenix.ConnTest`, also one from a helper module or a test file with its own
`@endpoint`. An ordinary `mix test` does not load it. Choose files that use
this ConnCase and the usual ConnTest verbs. Tests without the line may stand
in the same folder as long as they send no requests. They stay out of the pick.

```sh
python -m lesstests.suite.elixir --out run test/api_web/gatekeeper_test.exs
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'python -m lesstests.suite.elixir --file {file} --report {report}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.elixir --file checked/repaired.txt --report report.xml
```

The recorder sets one case at a time and seed zero. A call needs the owner
set in the test process. A request from another process or from a
test without the line, or an unfinished request, invalidates the run. An exception that leaves
the endpoint, as in `assert_error_sent`, is kept as a request without an
answer. A call straight to the endpoint or a real port is not recorded. A
request by controller action, such as `get(conn, :index)`, has no route and is
left out too. Check the request count.
Use JSON endpoints with ordinary buffered replies. The hook keeps binary
bodies and encodes ConnTest parameter maps with the Phoenix JSON library.
It omits headers. URLs and bodies can hold secrets. Keep recordings private.

Repair checks the file, line, module and name of every test. Tests that a loop
makes share one line, and Mix starts all of them. The hook stops those that are
not on the list. The output shows them as failed, but they do not count. On Elixir 1.18 or newer, one Mix start runs the whole list in
order. Older versions cannot load several files in order, so there every test
gets its own start. The same happens if Mix changes the order, for example
because it runs `async: true` modules first. Keep source files unchanged and
reset persistent state as needed. Tests sharing process memory can behave
differently. A failed test gives exit code 1. Discard the run if the helper
reports an error.
