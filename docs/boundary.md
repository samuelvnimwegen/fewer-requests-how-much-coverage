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
