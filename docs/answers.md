# Compare recorded answers

```bash
uv run lesstests answers --reference runs/plain1 runs/plain2 --run runs/selected
```

| Option | What it does |
|---|---|
| `--reference` | Read at least two independent recordings of the same suite and tests. The option can be repeated. |
| `--run` | Check a saved run. It may omit reference tests. |
| `--match` | Pair requests by `literal` case (default) or `shape`. |
| `--format` | Print `text` (default) or detailed `json`. |
| `--fail-on-unjudged` | Exit 3 for reference or run gaps without a difference. The default is 0. |

Changes exit 1 even with gaps. A complete match exits 0. Bad input exits 2. A crash prints a traceback and exits 4.
Both formats name each unjudged and extra exchange. Omitted tests are counted separately. Use independent references.

Literal matching keeps method, normalized route, command, caller role and request inputs. IDs issued earlier in a test
can replace literal values. The first visible credential in each test names its main caller. Shape mode drops input values.
Random inputs can prevent literal matches. Repeats pair by occurrence from zero. Reordering can mispair shape matches.

Only keys common to every reference are expected. A missing key in a test that ran counts once. JSON gives the case,
route, occurrence, first reference exchange and both values. Exchange and reference numbers start at one. Agreed
constant path parts print unless they echo an input. Body keys and values that echo an input, a header or a route part
of their exchange are hidden, inside longer text from four characters on. Either side can be hidden.

Status and decoded body leaves are compared. Lists are unordered at every depth and print as `[*]`. Each value's minimum
count across references is required. Volatile fields are masked across the same request shape. A `#item` entry keeps the
fields of one item together, for columns that agree or only gain values. A field that gains and loses values across
references is left out of items, so two items can trade its values unseen. A `?` marks a masked child. One deep change
can count for its leaf and for each item that holds it. Paths no reference has are ignored. JSON null prints as
`"null"`, a missing value as `null`. Base64 and gzip are decoded. For a response explicitly marked `br`, install the
optional `Brotli` package with bounded decoding support. A complete stream can expand to at most 8 MiB.
If decoding fails, the reader uses valid UTF-8 as is and warns for unreadable Brotli bytes. Other non JSON bodies
also count as one text or binary leaf.
