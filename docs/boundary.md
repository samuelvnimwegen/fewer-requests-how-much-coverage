# Boundary values

A limit describes one present request value in a Swagger 2 or OpenAPI 3 document.
Use `ApiLimits.parameter` for a query, path or header and `ApiLimits.field` for a JSON body path.
For example, `("pets", 0, "name")` selects the name in the first item.
A list parameter gives the limits of one item. Required means the key must be present.
A default does not restrict its value.

The reader follows local references and intersects the rules in `allOf`, including repeated properties.
It reads inclusive and exclusive bounds, `multipleOf`, character lengths, `enum` and `const`.
It rounds integer limits inward. An integer with a minimum of 1.5 starts at 2.
It records open number limits separately. It also reads the signed ranges of `int32` and `int64`.

A field with ambiguous rules has a skip reason. Examples include a reference cycle, `oneOf`,
`anyOf`, a pattern, an unfamiliar format and a list whose items must be unique.
The reader considers only nonnull scalar replacements. A listed null alone gives no replacement.

## Values to try

`ValueDomain.edges()` returns the distinct allowed values at the limits or in the list.
An open number bound moves to the next representable number inside. Integer and multiple
bounds use the first or last allowed multiple. The tool checks the decimal value it will send.
For example, the multiples of 0.1 between 0.11 and 0.39 give 0.2 and 0.3.
String lengths count Unicode code points. Text is cut or padded with `a`, up to 8192 characters.

Without bounds, the probes are 0 and 1, the empty string, or both booleans.
`random()` draws one allowed value with a seed. It returns None if it finds no safe draw.
`off_points()` checks the other side of a documented limit. A field without limits has no
proven invalid value. The separate fallback probes for undocumented values carry no claim
of validity and the boundary command does not use them.

A `WirePlan` identifies each request by position and operation, and each replacement by
its query name and occurrence, path name or JSON body path. It can be saved as JSON.

## The proxy plan

The proxy counts requests from zero in arrival order. Run one test at a time with sequential requests.
It changes a query occurrence, a whole path segment or a JSON leaf only when the operation matches.
It percent encodes the replacement in a URL and preserves the other values. Passthrough hosts
are neither counted nor changed. The recording holds the request sent to the service and the answer
returned to the test.

With two way translation, the proxy replaces exact matches of the new value with the original
in JSON and simple XML answers, including the first answer. It carries the new value forward in
later requests. It compares values as text. A matching field name wins, then the earliest swap.
An unrelated field with the same value can change too.

A plan can also send extra copies of a request after its answer arrives. The test never sees them.
`WireSession.log()` keeps the plan and the request count. It lists changed exchanges under
`changed`, extra copies with their answers or errors under `extras`, and unapplied edits and
copies under `missed`. Keep this log private. It can contain request headers and bodies.

## Candidates and stored runs

The finder reads query occurrences, path values and JSON leaves of a recorded test.
It leaves out values seen in earlier answers of the same test and can cap the items read
from each JSON list. This is a guess about where the test got each value. A coincidence can
hide a useful candidate. A packed list in a query is not treated as one of its items.

Each live run resets the local service, arms the proxy and runs one test from the recording's
compiled project. Its result includes the test outcome, the traffic and the wire log.
The store keeps separate runs by test, plan and repeat number. A proxy or JVM error can be retried.
The command checks a digest of the recording metadata, test files and API description before reuse.
Use a fresh store when the server, compiled tests or environment change.

## Choosing a value

The study tries only documented scalar values of tests that passed without proxy errors.
It skips a candidate when its constraints cannot be checked and records why. Both `float`
and `double` use the numeric limits in the description. Date probes use calendar dates,
with midnight UTC for `date-time`. The unseeded date probe starts at 1970-01-01.
A string in a path needs at least one character. Empty segments, dot segments and
replacements that match a different operation are skipped.

Each replacement runs alone. A value stays if the proxy applied it and the test still passed.
The first kept value for each place goes into a combined plan. The study checks each kept test
again with its plan and flags differences in outcome or answer statuses and missed edits.
A passing trial does not guarantee that all its changes work together.

## Reading the report

Run [boundary](commands.md#boundary) with a fresh output folder. Check the unsafe tests first.
Coverage uses the first final run per kept test. The column for any kept value also includes
the individual trials that passed. A trial can recover a lost item even when the combined
plan does not. Parameter values use the same closed sets as [select](commands.md#select).

A finding means the service reacted differently to a value the description allows.
Other inputs and the state of the service can still make a request invalid. Check the
saved exchange before treating a refusal, a missing resource or a changed echo as a bug.

To count possible edges from the description alone, run
`uv run python examples/count_boundary.py spec.json`. This counts each documented query
or path parameter and JSON leaf once per operation, with one example item per array.
It cannot tell which values tests actually send or which changes the service will accept.
