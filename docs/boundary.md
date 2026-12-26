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
