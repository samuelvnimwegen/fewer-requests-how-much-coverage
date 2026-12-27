# Postman collections

Run these commands in a project with Node.js and a Postman v2 collection. Only run
collections you trust. Check where the requests and scripts will send data first.
Keep the collection and run folder private. URLs and bodies can hold secrets and
an export keeps the original auth and variables.

## Record and pick

Install Newman in your project.

```bash
npm install --save-dev newman@6
```

If you use an environment, globals, data rows or several iterations, see
[which options to repeat](#use-an-environment-file) before recording.
For a collection that needs none of these, run the following commands.

```bash
lesstests postman --collection pets.json --out run
lesstests reduce --recording run/suite.jsonl --out pick
```

One test is one request item with its scripts, including inherited scripts. Its
id uses the original folder and item positions and names, so equal names work.
Keep using the same original file. Items and folders marked `disabled` are left out.
A script can jump over items with `setNextRequest`. Only visited items enter
the recording, in order of first visit. Loops and data rows count together.
A failed assertion, script error or request error in any visit fails the item.
An HTTP error status alone can be the answer the test expects. A skipped request
makes the item skipped unless it also failed.

When an item fails, the command writes the recording or repair report and exits
with code 1. This stops a chain of commands joined by `&&`. If Newman finished
the collection, continue at `lesstests reduce` to pick from the passing items.

The reporter reads Newman events. With `pm.sendRequest`, Newman's JSON report
can repeat the last request in place of earlier ones. The events keep each
answer with its request, including requests from scripts, without a proxy.
The [recording](any-suite.md) keeps no headers. It stores raw, URL encoded and
GraphQL bodies. For a file or multipart upload it still keeps the request and
answer. A warning counts the omitted request bodies per item. These calls
cannot contribute coverage from the missing fields. Newman gives a status for
each redirect and only the final answer body. An unanswered request has no
call in the recording.

## Check the pick and export it

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'lesstests postman --collection pets.json --kept {file} --checks run/checks.json --report {report}' &&
lesstests postman --collection pets.json --kept checked/repaired.txt --export smaller.json &&
npx newman run smaller.json
```

For a stateful service, give [repair](commands.md#repair) a `--before` command
to reset it before each run. Check `green` in `checked/repair.json` before using
the result. A dropped item may have set an environment variable or controlled
which request runs next. The JUnit report marks missing or skipped items red.
It also checks each item's iterations, visits and number of active assertions
against `run/checks.json`. Equal counts do not prove the same assertions ran.
Repair only tries adding earlier items. A changed jump can still need manual work.

For a [CI job](commands.md#run-the-finished-list) keep `smaller.json` in Git and run the last line there.

`--export` writes a new file without running it. It keeps selected items in
their original order with their enclosing folders, scripts, variables and auth.
Use `--kept pick/cover.txt` to export the unchecked pick instead. A pick covers
traffic items and can drop a test that checked something unique.

The export is a snapshot. Record and export again when you change the collection.

## Use an environment file

The export keeps the collection variables. It does not include values from
`local.json`. Without that file, Newman can call a different URL even after
repair passed. Check the target before running the collection.

Use the same file when recording, inside `--run` and on the final Newman command.
This example assumes the API needs no reset between runs.

```bash
lesstests postman --collection pets.json --environment local.json --out run &&
lesstests reduce --recording run/suite.jsonl --out pick &&
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'lesstests postman --collection pets.json --environment local.json --kept {file} --checks run/checks.json --report {report}' &&
lesstests postman --collection pets.json --kept checked/repaired.txt --export smaller.json &&
npx newman run smaller.json --environment local.json
```

Repeat any other inputs in the same three places. Newman also accepts JSON data rows.

| Record and check with `lesstests postman` | Run the export with `npx newman run` |
|---|---|
| `--globals globals.json` | `--globals globals.json` |
| `--data rows.csv` | `--iteration-data rows.csv` |
| `--iterations 3` | `--iteration-count 3` |
