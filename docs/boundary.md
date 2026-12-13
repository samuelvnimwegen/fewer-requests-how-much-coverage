# Boundary values

The Boundary values step swaps values in the requests of a reduced suite for edges of the API description. This page explains where the edges come from. The parts that change a request in flight and that try each edge build on it.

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
