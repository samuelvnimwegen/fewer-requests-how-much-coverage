# Record Hurl tests

I ran this recipe with [Hurl 4.3 to 8.1](https://hurl.dev/docs/running-tests.html)
and curl. One test is **one complete Hurl file**. Use one relative path per
file and keep the same working directory throughout. Keep a request and every
request that uses its captures together. A pick can drop a file, but cannot
cut this chain in half.

Use `{{api}}` for the base URL in every file. For example, on a test API
that needs seed data, save this as `flows/seed.hurl`.

```hurl
POST {{api}}/pets
{"name": "seed"}
HTTP 201
```

Save the check as `flows/check.hurl`.

```hurl
POST {{api}}/pets
{"name": "chain"}
HTTP 201
[Captures]
pet_id: jsonpath "$.id"

GET {{api}}/pets/{{pet_id}}
HTTP 200
[Asserts]
jsonpath "$.pet" == "rex"
```

## Record and pick

Start [watch with a local control port](control.md) in a fresh folder.

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

Save this as `record.sh`. Hurl writes the path as the JUnit case name with
no class, so the id is `#` followed by the path. Pass files in suite order.
Use no directories or repeated paths. Stop if a control call fails.

```sh
set -eu
status=0
curl -fsS --data-raw '' "$CONTROL/begin"
for file do
    test -f "$file"
    curl -fsS --data-raw "#$file" "$CONTROL/start"
    if hurl --test --jobs 1 --variable "api=$API" -- "$file"; then
        outcome=passed
    else
        outcome=failed
        status=1
    fi
    curl -fsS --data-raw "#$file" "$CONTROL/$outcome"
done
curl -fsS --data-raw '' "$CONTROL/done"
exit "$status"
```

```sh
CONTROL=http://127.0.0.1:7702 API=http://127.0.0.1:7700 sh record.sh flows/seed.hurl flows/check.hurl
# Stop watch with Ctrl+C after the last file.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

## Check the picked files

Save this as `pick.sh`. It keeps each path as a single argument. Hurl runs
files in parallel by default in test mode, so keep `--jobs 1`.

```sh
set -eu
list=$1
report=$2
set --
while IFS= read -r id; do
    case "$id" in
        '#'*.hurl) file=${id#?} ;;
        *) exit 2 ;;
    esac
    test -f "$file"
    set -- "$@" "$file"
done < "$list"
test "$#" -gt 0
exec hurl --test --jobs 1 --variable "api=$API" --report-junit "$report" -- "$@"
```

Point the tests back at the API. Replace the reset command with one that gives
each run fresh test data. Keep the two scripts on the same Hurl settings.
Avoid options that skip entries, disable assertions or save state between files.

```sh
export API=http://127.0.0.1:7701
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --before 'curl -fsS -X POST "$API/reset"' --run 'sh pick.sh {file} {report}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
curl -fsS -X POST "$API/reset" && sh pick.sh checked/repaired.txt report.xml
```

Read `green` in `checked/repair.json` before using `checked/repaired.txt`.
My example needed the seed file to leave data on the server. The pick kept
the two requests in the check file but dropped the seed. The check failed
alone and passed twice after repair put the seed back.
