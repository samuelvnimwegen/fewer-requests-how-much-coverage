# Run pytest with Docker Compose on Linux

| API | pytest | lesstests | Where the tests find the proxy |
|---|---|---|---|
| Compose | Host | Host | [Host loopback](#host-tests) |
| Compose | Compose | Host | [Bridge gateway](#host-proxy) |
| Host | Compose | Host | [Bridge gateway](#host-api) |
| Compose | Compose | Same container as pytest | [Container loopback](#tool-inside-the-test-container) |

Use one Linux host so pytest and the proxy share a clock. These examples use
serial tests in `test_api.py` that read `API_URL`. Install pytest and lesstests
where the tests run. Use fresh output folders. For a stateful API, reset it
before recording and use [repair with a reset](commands.md#repair) for each rerun.

Use two terminals in the project folder. For a container API, export
`API_PORT` in both with the port inside the `api` service. Publish it on loopback with `127.0.0.1::${API_PORT}`
when the host needs it. Set `P` in terminal 2 to the port printed by `watch`.
Stop `watch` with Ctrl+C in terminal 1 after pytest finishes, before `join`.

Before you trust the pick, compare the API access log for this run with the
requests that `join` reports, both inside and outside tests. Include setup
and cleanup. For a container API, use `docker compose logs --no-log-prefix api`
if it logs requests to the console. Exclude health checks and unrelated traffic.
If calls are missing, check that every client uses `API_URL`.

## Host tests

```sh
# Terminal 1
docker compose up -d --wait --no-build --pull never api
API=$(docker compose port api "$API_PORT")
lesstests watch --listen 0 --upstream "$API" --out run-a
# Terminal 2
API=$(docker compose port api "$API_PORT")
API_URL=http://127.0.0.1:$P python -m pytest -q -p lesstests.suite.plugin --lesstests-marks run-a/marks.jsonl test_api.py
lesstests join --run run-a
lesstests reduce --recording run-a/suite.jsonl --out pick-a
API_URL=http://$API lesstests repair --order pick-a/order.txt --kept pick-a/cover.txt \
  --out checked-a --run 'python -m pytest -q {tests} --junitxml={report}'
```

## Host proxy

Give the `tests` service a writable bind mount `${PWD}:${PWD}` and
`working_dir: ${PWD}`. Repair passes an absolute report path. Run as your
host uid and gid so both sides can read the marks and reports.

**Only use the gateway on a trusted network.** Other clients that can reach
it can send requests through the proxy and change the recording. Keep the
proxy on loopback by running the tool inside the test container if in doubt.
Export `COMPOSE_PROJECT_NAME` in both terminals. Use the default Compose
bridge. The name `host.docker.internal` may be missing on Linux.

```sh
# Terminal 1
docker compose up -d --wait --no-build --pull never api
API=$(docker compose port api "$API_PORT")
GW=$(docker network inspect "${COMPOSE_PROJECT_NAME}_default" --format '{{(index .IPAM.Config 0).Gateway}}')
lesstests watch --listen "$GW:0" --upstream "$API" --out run-b
# Terminal 2, copy GW from terminal 1
DIRECT=api:$API_PORT
API_URL=http://$GW:$P docker compose run --rm --no-deps -T -e API_URL tests \
  python -m pytest -q -p lesstests.suite.plugin --lesstests-marks run-b/marks.jsonl test_api.py
lesstests join --run run-b
lesstests reduce --recording run-b/suite.jsonl --out pick-b
API_URL=http://$DIRECT lesstests repair --order pick-b/order.txt --kept pick-b/cover.txt \
  --out checked-b --run 'docker compose run --rm --no-deps -T -e API_URL tests python -m pytest -q {tests} --junitxml={report}'
```

## Host API

Use the same mount and network precautions as for the host proxy.
Create the network first. Bind your test API to the gateway only if you
trust everyone who can reach it. Set `HOST_PORT` to its port.

```sh
# Terminal 1
docker compose run --rm --no-deps -T tests true
GW=$(docker network inspect "${COMPOSE_PROJECT_NAME}_default" --format '{{(index .IPAM.Config 0).Gateway}}')
# Start the API on $GW, then start the proxy
lesstests watch --listen "$GW:0" --upstream "$GW:$HOST_PORT" --out run-b
# Terminal 2, copy GW and HOST_PORT
DIRECT=$GW:$HOST_PORT
# Continue with the host proxy commands from API_URL=http://$GW:$P
```

## Tool inside the test container

Start the API first. Share a writable folder for the results and open two
shells in the same container. A second `compose run` has its own loopback.

```sh
# Terminal 1
docker compose run --rm --no-deps --name my-tests -e API_PORT tests sh
python -m lesstests watch --listen 0 --upstream "api:$API_PORT" --out run-d
# Terminal 2
docker exec -it my-tests sh
# Set P inside this shell
API_URL=http://127.0.0.1:$P python -m pytest -q -p lesstests.suite.plugin --lesstests-marks run-d/marks.jsonl test_api.py
python -m lesstests join --run run-d
python -m lesstests reduce --recording run-d/suite.jsonl --out pick-d
API_URL=http://api:$API_PORT python -m lesstests repair --order pick-d/order.txt --kept pick-d/cover.txt \
  --out checked-d --run 'python -m pytest -q {tests} --junitxml={report}'
```

For [other runners](control.md), `--control` accepts test ids and outcomes
without authentication. It stays on 127.0.0.1 even when the proxy listens
on the gateway. A host alias cannot reach that listener from the bridge.
Run the callbacks and `watch` together on the host or inside one container.
