# Twins

A reduced suite misses what its dropped tests reached. A twin tries to win part of that back without adding a test. The proxy lets every request of a kept test through as it is. After the service answered a request, the proxy also sends copies of it with one value changed. Such a copy is a twin. The test never sees a twin or its answer.

A twin whose status is the same in two healthy runs has that status as its expected status from then on.

## Which values a twin changes

A twin starts from a request of a kept test that passed in Record. That request is the carrier. A twin may change a query value, a path value or a leaf of a JSON body, as long as the value did not come from an earlier answer in the same test. The test is: the value as text equals a value of an earlier JSON or XML answer. So an id the service issued stays as it is.

## Where the new value comes from

There are three arms. Arm `T` sets the number of twins per carrier. The other two give a carrier at most that number.

| Arm | Sources, in order |
|---|---|
| `T` | Values that dropped tests sent on the same operation, then off points, then edges |
| `TR` | Random valid values, drawn with a seed |
| `TF` | Generic changes with no knowledge of limits or of dropped tests: drop the field, set it to null, swap its type, repeat a text 1,000 times, negate a number |

* A dropped request goes to the carrier of its operation that differs from it in the fewest values. Each value where the two differ gives one twin.
* Edges and off points come from the API description, as in [Boundary values](boundary.md).
* Arm `T` sets the number of twins per carrier. `TR` and `TF` take the candidates of a carrier in turn until they reach that number or have no new value left. The kinds of `TF` rotate over the candidates, so each candidate meets each kind.
* A twin that would send the carrier's own value, or repeat an earlier twin, is left out.
* A null can only go in a body. A path value and a body that is one bare value cannot be dropped. In a query or a path a type swap sends `x` for a number and `1` for a text.

## Caps

`--cap-carrier` limits the twins per carrier (default 4) and `--cap-test` the twins per test (default 12). The caps cut arm `T`. Within a test the twins of an earlier source win, then those of an earlier request. The control arms then follow the counts of `T`. So they send at most as many twins per carrier as `T`, and fewer when a carrier has too few values to draw or change.
