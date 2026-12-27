# Robot Framework and RequestsLibrary

I ran small public demos with Robot Framework 7.5.1 and RequestsLibrary 0.9.7.
A small suite with Robot Framework 5.0.1 and 6.1.1 also gave the right pick.
Install lesstests in the Python environment that runs Robot. Use a fresh project
state and keep logs private. If your tests read the address from a variable,
[one `auto` command](commands.md#suite-wrappers) can replace the steps below. Start [watch with a control port](control.md).

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

In another terminal set the variable your tests use for the API address.
Leave the Robot options and suite paths after `--`. Run serially without Pabot.

```sh
python -m lesstests.suite.robot --control 7702 -- --variable API_URL:http://127.0.0.1:7700 tests
# Stop watch with Ctrl+C before joining.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'python -m lesstests.suite.robot --file {file} --report {report} -- --variable API_URL:http://127.0.0.1:7701 tests'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.robot --file checked/repaired.txt --report report.xml -- --variable API_URL:http://127.0.0.1:7701 tests
```

Use the same files, options and working directory. Add [a reset command](commands.md#repair)
for persistent state. The helper matches the file and test name literally, even for
`*` and `?`. Give tests in one file distinct names. Test setup and teardown belong
to that test. Suite hooks stay outside and count as unowned. If a listener retries
a case in this run, only the final attempt owns calls. Repair counts the case as
[red](commands.md#how-repair-works) if the full run did not need the retry.
Discard a run on callback or runner errors. A matching pick can still need earlier tests.
