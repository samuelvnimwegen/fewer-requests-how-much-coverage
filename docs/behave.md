# Behave REST scenarios

I ran small public demos with Behave 1.3.3 and a small suite with 1.2.6. Install lesstests in the project's
Python environment. Use the default serial runner without BehaveX. If your steps
read the address from a variable, [one `auto` command](commands.md#suite-wrappers) can replace the
steps below. Start
[watch with a control port](control.md) and keep all output private.

```sh
lesstests watch --listen 7700 --upstream 7701 --out run --control 7702
```

In another terminal set the URL your steps read. Keep all Behave options and
feature paths after `--`. The helper leaves your `environment.py` in place.

```sh
API_URL=http://127.0.0.1:7700 python -m lesstests.suite.behave --control 7702 -- features
# Stop watch with Ctrl+C before joining.
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
API_URL=http://127.0.0.1:7701 lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
  --run 'python -m lesstests.suite.behave --file {file} --report {report} -- features'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
API_URL=http://127.0.0.1:7701 python -m lesstests.suite.behave --file checked/repaired.txt --report report.xml -- features
```

Each id names the feature path, the line and the name of the scenario, such as
`behave/features/pets.feature#4 Add a pet`. An example row adds its cells. When an edit
moves another scenario to that line, the pick stops. Record again after such an edit.
Scenarios with the same name can still change places unseen. Older lists without names
keep working by line.
Keep files, arguments and working directory unchanged. Use distinct source lines.
The helper wraps each scenario attempt, including its hooks and cleanup. Only the
final attempt owns requests. Repair counts a scenario as [red](commands.md#how-repair-works)
if it passes only on a retry that the full run did not need. Suite, feature and rule hooks run outside these
windows and count as unowned. Discard a run on callback or runner errors.
Add [a reset command](commands.md#repair) for state that survives between runs.
