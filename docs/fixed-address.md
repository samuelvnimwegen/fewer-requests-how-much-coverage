# My tests have a fixed address

Leave the plain HTTP URL in your tests. If the server chooses its port at
run time, see [Changing local ports](#changing-local-ports). For a known API
port, here 7701, use a fixed upstream.

```sh
lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out run
```

In another terminal, keep your [usual test marks](any-suite.md) and set the
proxy for the test process only. Clear both forms of `no_proxy`. Some clients
still bypass localhost. Check the table below.

```sh
http_proxy=http://127.0.0.1:7700 no_proxy= NO_PROXY= \
  python -m pytest -p lesstests.suite.plugin --lesstests-marks run/marks.jsonl
```

| Client | Setting that worked for localhost and 127.0.0.1 |
|---|---|
| Requests, HTTPX, urllib and curl | Use the variables above. curl needs lowercase `http_proxy`. |
| aiohttp | The same variables work only if the session trusts the environment with `trust_env=True`. |
| WebSocket in Python | `websockets` 17.4 and `websocket-client` 1.9.2 use the variables above. aiohttp 3.14.5 needs `trust_env=True` and also `ws_proxy=http://127.0.0.1:7700`. |
| Tornado 6.6.2 | Its HTTP client and its `websocket_connect` ignore the variables. For a server in the test process use [`--in-process`](pytest.md). Otherwise change the address in the tests. |

A suite can use one client for REST calls and another for WebSockets. If only the first
one follows the settings, the proxy sees the REST calls of a test and not its WebSocket.
The pytest plugin notices this for Tornado, aiohttp and `websockets`. `join` names such a test and every pick keeps
it. With another client or runner, check that `reduce` reports your
WebSocket calls.

A request that a test writes by hand on a plain socket also goes around the proxy,
and `join` can miss it. Look for a helper that polls the server with a normal client
and a test that then writes its own request. The recording holds only the calls of
the helper, so `reduce` can drop the test. Put the ids of such tests in a file, one
per line as in `run/suite.jsonl`, and give it to [`reduce --keep`](any-suite.md).

Use this only for tests that call one API. The proxy sends every request to
`--upstream`, even if the client names a different host. A client
can send CONNECT for plain HTTP. A TLS handshake is refused and counts as
unanswered. Stop `watch` with Ctrl+C, run `lesstests join --run run` and check
the request count against the API log. Remove the proxy settings before repair.

## Changing local ports

If each test starts a new server on a free port, start this listener instead.
Then run the same test command with the proxy settings above.

```sh
lesstests watch --listen 7700 --upstream any-local --out run
```

**Use only on a trusted machine.** This lets other local processes reach
any HTTP service on loopback through the proxy. The listener and destinations
must use `127.0.0.0/8`, `::1` or `localhost` (always treated as `127.0.0.1`).
Other host names, remote addresses and requests back to the proxy are refused.
A request whose `Host` header differs from its address gets a 403. A relay that copies
this header can cause that too. Run such tests without the proxy.

The client must send a full HTTP URL or use CONNECT followed by plain HTTP.
Calling the proxy directly with just a path gives it no destination.
Check the recorded count before trusting a pick.

All ports count as one API. To keep two APIs separate, use one
`--service NAME LISTEN UPSTREAM` per API with known ports.
