# Record Phoenix ConnTest requests

ConnTest calls the endpoint in the test process. From the Mix project root,
use Python with lesstests installed and put Elixir and Mix on PATH.
In the shared ConnCase, make this the last line of the quote block in `using do`.
It must come after `@endpoint` and after `use MyAppWeb, :verified_routes`, which sets
`@endpoint` again. With the line above it, the run stops with no requests recorded.

```elixir
if Code.ensure_loaded?(LessTests), do: apply(LessTests, :install, [__MODULE__])
```

After this, [one `auto` command](commands.md#suite-wrappers) can replace the steps below.
The Python helper loads the hook. An ordinary `mix test` leaves the endpoint
alone. Choose files that use this ConnCase and the usual ConnTest verbs.

```sh
python -m lesstests.suite.elixir --out run test/api_web/gatekeeper_test.exs
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'python -m lesstests.suite.elixir --file {file} --report {report}'
```

The recorder sets one case at a time and seed zero. A call needs the owner
set in the test process. A task calling the wrapper separately, a missing
owner or an unfinished request invalidates the run. An exception that leaves
the endpoint, as in `assert_error_sent`, is kept as a request without an
answer. Direct endpoint calls,
custom dispatch and real ports bypass the wrapper. Check the request count.
Use JSON endpoints with ordinary buffered replies. The hook keeps binary
bodies and encodes ConnTest parameter maps with the Phoenix JSON library.
It omits headers. URLs and bodies can hold secrets. Keep recordings private.

Repair starts Mix once per selected id in list order and checks the file,
line, module and name. Each line must select one test. Keep source files
unchanged and reset persistent state as needed. Tests sharing process
memory can behave differently. A failed test gives exit code 1. Discard
the run if the helper reports an error.
