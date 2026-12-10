# Boundary values

The Boundary values step swaps values in the requests of a reduced suite for edges of the API description. This page explains where the edges come from, how the proxy changes a request in flight, which values of a test count as candidates, how one test runs under a plan, and how the `boundary` command tries each value.

## Limits

`http/limits.py` reads the limits of a value from an OpenAPI 3 or Swagger 2 document.

| Limit | Key in the description | Example |
|---|---|---|
| Lowest | `minimum` | `orderId` is at least 1 |
| Highest | `maximum` | `orderId` is at most 10 |
| Shortest | `minLength` | a name has at least 1 character |
| Longest | `maxLength` | a name has at most 30 characters |
| Listed values | `enum` | a status is `available`, `pending` or `sold` |

It also reads the type (`integer`, `number`, `string` or `boolean`) and whether the value is required.

* `ApiLimits.parameter` finds a query, path or header parameter of an operation.
* `ApiLimits.field` finds one value in the JSON request body by its path, like `("category", "id")` or `(0, "username")`.
* Local `$ref`s and `allOf` are followed. `anyOf` and `oneOf` are not read, so a value below them has no limits.
* A list parameter gives the limits of its items.
* An exclusive limit of an integer moves one step inside, so "below 30" becomes a highest of 29. An exclusive limit of a number stays where it is.
* A `format` such as `int64` and a `pattern` are not read as limits, so a random valid value can break them.

## Values to try

`boundary/values.py` turns the limits of one value into the values to try. The type comes from the description. A value the description does not hold takes the type of what the test sent.

| Kind of value | From a limit | Without any limit |
|---|---|---|
| Edge | The lowest, the highest, a text of the shortest and of the longest length, each listed value | `0` and `1` for a number, the empty text for a string, `false` and `true` for a boolean |
| Off point | One below the lowest, one above the highest, a text one character shorter or longer, one value outside the list | `-1` for a number, a text of 1,000 characters for a string, none for a boolean |
| Random valid value | Inside the limits, or one of the listed values | An integer that fits in 32 bits for an integer or a number, a text of 1 to 20 letters and digits for a string, `false` or `true` for a boolean |

* A text of a given length is the sent text, cut or filled with the letter `a`.
* The value outside a list is the longest listed text plus an `x`, or one above the highest listed number.
* A random value comes from a `random.Random` the caller seeds, so the same seed gives the same value.

## Changing a request in flight

The proxy can apply a plan to the traffic of one test run. The test code stays as it is. `wire/plan.py` holds the plan, `wire/rewrite.py` reads and replaces single values, and `wire/session.py` keeps the state and the log of one run.

```python
session = WireSession(plan, api)
proxy.wire(session)  # before the test starts
...  # the test runs alone
proxy.wire(None)
log = session.log()
```

### What a plan holds

| Part | What it says |
|---|---|
| `edits` | Each edit names a request by its place in the test (0 for the first request) and by its operation, one value of that request, and the new value. |
| `translate_back` | A switch. See "Two way" below. |
| `extras` | Requests the proxy sends by itself. Each one is a copy of a request of the test with some values changed. |

A value sits in one of three places:

| Place | Written as | Example |
|---|---|---|
| A query value | the name and which of its repeats | `{"location": "query", "path": ["status", 0]}` |
| A path value | the name in the route of the operation | `{"location": "path", "path": ["petId"]}` |
| A leaf of a JSON body | its path in the JSON | `{"location": "body", "path": [0, "username"]}` |

* The proxy counts the requests of the run in the order they arrive. So a plan fits a test that runs alone and sends one request at a time.
* The intercepting proxy leaves a request to a passthrough host alone. It gets no place and no edit, since the recording does not hold it either.
* An edit is applied only when the request at its place belongs to the operation the edit names. A request that fits no operation goes by its method and path, like `DELETE /store/inventory/999`. Such a request has no path values.
* A replaced value changes only its own bytes. The rest of the query, the path and the body stay as the test wrote them.
* A body counts as JSON when its content type says so and it parses. Form bodies and XML bodies are not edited.
* The recording of the run holds each request as it reached the service, and each answer as the test got it.

### Two way

With `translate_back` the proxy keeps each swap it made: the value of the test and the value it sent in its place.

* Wherever an answer from then on holds exactly the sent value, the test gets its own value again. That includes the answer to the changed request itself. This covers every leaf of a JSON answer and every element of an XML answer that holds only text. The comparison is on the text of the value, so the number `0` in an answer fits a `0` sent in a path.
* A later request of the test that carries the test's own value goes on with the sent value. The request that was edited itself is not translated again.
* When several swaps fit one value, the swap with the same field name wins, then the first one made.
* A translated answer loses its `ETag` and digest headers, and a gzip answer goes on unpacked.

The translation is by value alone. An answer that holds the sent value for another reason gets translated too. The log says how many values each answer got back.

### Extra requests

An extra request names the place and operation of a request of the test, the changes to make, and a tag for the log. The proxy copies the request as the test sent it, applies the changes, and sends the copy after the service answered the test's request and before the test gets that answer. So the order on the service is fixed. The test never sees the copy or its answer, and the recording of the run does not hold it.

### The log

`WireSession.log()` gives the plan, the number of requests seen, and three lists.

| List | One row per | Fields |
|---|---|---|
| `changed` | exchange whose request or answer the proxy changed | `position`, `operation`, `original` (the request of the test), `sent`, `edits`, `carried` (values translated into a later request), `upstream` (the answer of the service), `translated_back` (how many values the answer got back) |
| `extras` | extra request that was sent | `position`, `tag`, `operation`, `request`, and `response` or `error` |
| `missed` | edit or extra request that found nothing to act on | the planned entry and `found`: the operation that was there, that the request has no such value, or that no request came |

## Candidates

A candidate is a value in a request of a kept test that passed in Record: a query value, a path value that fills a name of the route, or a leaf of a JSON body.

* A value that an earlier answer of the same test held is no candidate, since the test did not make it up. The check is on the whole value: a leaf of a JSON answer or a word of another answer. A short value such as `1` is left out by this rule whenever an earlier answer holds a `1` anywhere.
* A null in a body has no type and is left out unless the description gives one.
* A value in a form body or an XML body is no candidate.
* A cap on list items leaves out every body value past the first `N` items of a JSON list. A body with a list of 1,000 users has 8,000 values otherwise.

## One test under a plan

A try is one test alone after a reset, as in Record, with one plan at the proxy. The run keeps the outcome of the test, its time, the traffic and the log of the plan. The tail of the console output is kept for a test that did not pass.

The step resets before every test, so it only takes a recording that did the same. A recording that reset once per class, as Fineract does, is refused with a message. Its tests ran on data an earlier test of the class left behind, and alone after a reset they could go red under any plan.

Every run lands in a store, a folder with one file per run: `<test id>/<key of the plan>-<index>.json`. The index tells repeats of the same plan apart. A run that the store holds is never made again, and a job that finds every run in the store starts no service.

## The boundary command

`lesstests boundary` takes a recording and a list of kept tests. It finds the [candidate values](#candidates), tries new values one at a time, keeps the ones the tests accept, and then runs the reduced suite with every kept value in place.

```bash
uv run lesstests boundary --recording runs/petstore-single --kept kept.txt --out runs/petstore-single-boundary
uv run lesstests boundary --recording runs/petstore-single --kept kept.txt --out runs/petstore-single-boundary --live
```

Without `--live` the command prints the number of runs and a time estimate, and it starts no service. It stops at the first run the store does not hold. When the store holds every run, it writes the report. Each run is [one test under a plan](#one-test-under-a-plan), so the estimate is the number of runs times the time Record took per test.

| Option | What it does |
|---|---|
| `--kept` | A text file with one kept test id per line, such as the tests of one Selected suite |
| `--out` | The folder for the report of this run |
| `--store` | A folder of test runs to reuse (default `runs` in `--out`). Arms and budgets that share a store never repeat a run. |
| `--random SEED` | Tries one random valid value per candidate, the control "Random values". Without it every candidate gets its edges. |
| `--two-way` | Lets the proxy give the test its own value back in answers and carry the new value into later requests |
| `--final-runs` | How often the reduced suite runs at the end with every kept value in place (default 3) |
| `--list-items N` | Only the first `N` items of each JSON list get new values. A body with a list of 1,000 users has 8,000 values otherwise. |
| `--live` | Starts the service for the runs the store does not hold |

### The keep rule

A value stays when the test has the outcome it had in Record. Every refused value gets one reason:

| Reason | When |
|---|---|
| service answered another status class | The answer to the changed request has another status class than in Record |
| echo not exact | With `--two-way` only: the status class is the same, the recorded answer shows the test's own value coming back, and the new value did not come back |
| test went red | Everything else |

* A value that equals the test's own value changes nothing. It is counted and not run.
* The echo check reads JSON answers. The answer field at the path of the candidate decides, else the fields with its name. Without such a field any place of the recorded answer that holds the own value may carry the new one. An answer that still holds the own value in every such place gets no note, since the value was there for another reason.
* A candidate with several kept values carries the first one into the reduced suite. The order is: listed values, lowest, highest, shortest, longest. The fallback order is `0`, `1` for a number and `false`, `true` for a boolean.
* A random value comes from the seed and the name of the candidate, so it is the same in every run and every order.

### The report

`report.md` and `boundary.json` in `--out` hold:

| Part | What it says |
|---|---|
| Values | Candidates found, tried and kept. Values tried, kept and refused with the reason, per kind of limit. |
| Cost | Test runs and seconds to find the values, the final runs, and the changed and extra requests in one run of the reduced suite |
| Safety | The kept tests whose outcome or answer statuses differ from Record in any final run |
| Coverage | Per RESTCov criterion, for all RESTCov items and for the tool's own parameter values: the items of the full suite, of the kept tests, the items lost, the lost items the reduced suite reaches again, the items beyond the full suite, and the items the kept tests reached that the reduced suite no longer reaches. "By any kept value" also counts the kept values the reduced suite does not carry. |
| Findings | Valid values the service refused, did not find or answered with a server error, and values that did not come back exactly |

The other files in `--out`: `runs/` is the store, `reports/` the framework output of the last run of each test, `logs/` and `restcov/` the RESTCov logs and reports of the final suite and of every kept value. Every report makes these two again, so logs of an earlier report in the same folder are never counted.
