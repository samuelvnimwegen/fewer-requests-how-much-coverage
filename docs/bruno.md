# Record a Bruno collection

I used [Bruno CLI](https://docs.usebruno.com/bru-cli/run/options) 4.4.0 with
Node.js 22.23.5. Run from the folder with `bruno.json`. Put `bru` on PATH
and run Python in the environment where you installed lesstests.

## Keep each chain together

One test is **one complete folder**. Give each independent flow its own top
level folder of `.bru` requests. Use Bruno's sequence numbers to order them.
For example, the first request in `check pets` can create a pet and save
`res.getBody().id` with `bru.setVar` in its response script. The next request
can read `{{api}}/pets/{{pet_id}}` using that value saved as `pet_id`.
A pick keeps or drops both together.

Each folder runs in a fresh Bruno process. Keep cookies, runtime variables
and every request that needs them in the same folder. A shared login in
another folder will not carry over. Server state can still pass between
folders. Set the base URL in each request to `{{api}}`, including any calls
made by scripts. Only run collections you trust. Keep the run and logs private.

## Record and pick

Start [watch with a local control port](control.md) in a fresh folder.

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

In a second terminal give the folder names in run order. The helper supplies
`api` with `--env-var`, waits for each folder and sends one outcome to watch.
An id is `bruno#` followed by the folder name.

```sh
python -m lesstests.suite.bruno --api http://127.0.0.1:7700 --control 7702 seed "check pets"
# Stop watch with Ctrl+C after the run.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

Use flat folders without symlinks, with at least one check per folder.
A failed assertion fails the folder. The helper reads Bruno's JUnit report
and refuses skipped, missing or repeated requests or a verdict that conflicts
with the CLI exit code. Avoid loops, jumps, data iterations and parallel runs.
After an incomplete run, fix the collection and record again.

## Check the pick

Point the helper back at the API. Replace the reset command with one that
gives your API fresh test data before every run. Use the same collection
and folder names throughout.

```sh
export API=http://127.0.0.1:7701
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --before 'curl -fsS -X POST "$API/reset"' \
    --run 'python -m lesstests.suite.bruno --api "$API" --file {file} --report {report}'
```

Bruno reports individual assertions. The helper writes one JUnit case for
each complete folder. In my example the check still needed data left by
`seed`. It failed alone, then passed twice when repair restored that folder.
Check `green` in `checked/repair.json` before using `checked/repaired.txt`.
