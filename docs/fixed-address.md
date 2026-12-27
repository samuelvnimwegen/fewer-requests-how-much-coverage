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
| Requests, HTTPX, urllib, Axios on Node and curl | Use the variables above. curl needs lowercase `http_proxy`. |
| aiohttp | The same variables work only if the session trusts the environment with `trust_env=True`. |
| WebSocket in Python | `websockets` 17.4 and `websocket-client` 1.9.2 use the variables above. aiohttp 3.14.5 needs `trust_env=True` and also `ws_proxy=http://127.0.0.1:7700`. |
| Tornado 6.6.2 | Its HTTP client and its `websocket_connect` ignore the variables. For a server in the test process use [`--in-process`](pytest.md). Otherwise change the address in the tests. |
| Node fetch (22.23.5) | Add `NODE_USE_ENV_PROXY=1` to those variables. Node then prints a warning. If a test compares the error output, also set `NODE_OPTIONS=--disable-warning=UNDICI-EHPA`. |
| WebSocket in Node 22.23.5, `ws` 7 and 8, socket.io 4 | Node's own `WebSocket` needs `NODE_USE_ENV_PROXY=1`. The packages also need [a small file](#websocket-packages-on-node). |
| Rust reqwest 0.12.23 | Use the variables above with system proxy support enabled. Clear any conflicting `HTTP_PROXY`. |
| Java HttpClient, HttpURLConnection and OkHttp | Use `-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts=` in the test JVM. The last option clears the local bypass. |
| Apache HttpClient 4 and 5 | The Java options worked with `HttpClients.createSystem()`. `createDefault()` ignored them. |
| Netty | Point the application's `HttpProxyHandler` at `127.0.0.1:7700`. Netty alone ignored the Java options. |

A suite can use one client for REST calls and another for WebSockets. If only the first
one follows the settings, the proxy sees the REST calls of a test and not its WebSocket.
The pytest plugin notices this for Tornado, aiohttp and `websockets`. The Node helper
notices it in Jest, Vitest, Mocha and `node:test` (tried with Node 18.20 and newer) for
`ws`, socket.io and Node's own `WebSocket`. `join` names such a test and every pick keeps
it. With another client or runner, such as Playwright, check that `reduce` reports your
WebSocket calls.

A request that a test writes by hand on a plain socket also goes around the proxy,
and `join` can miss it. Look for a helper that polls the server with a normal client
and a test that then writes its own request. The recording holds only the calls of
the helper, so `reduce` can drop the test. Put the ids of such tests in a file, one
per line as in `run/suite.jsonl`, and give it to [`reduce --keep`](any-suite.md).

Use this only for tests that call one API. The proxy sends every request to
`--upstream`, even if the client names a different host. Node fetch and Netty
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
Go's default HTTP client bypasses the proxy for loopback even with an empty
`no_proxy`. Check the recorded count before trusting a pick.

All ports count as one API. To keep two APIs separate, use one
`--service NAME LISTEN UPSTREAM` per API with known ports.

## WebSocket packages on Node

The `ws` package opens its own connection and ignores `http_proxy`. The
socket.io client uses `ws`. The tests still pass, but the proxy never sees
their WebSockets. `lesstests join` then names the first of those tests, and every
pick keeps them.

If the server runs inside the test process, record with
[`--in-process`](javascript.md#a-server-in-the-test-process) and skip this section. Otherwise save this as
`ws-proxy.cjs`. It makes `ws` connect the way other Node requests do.

```js
const http = require("node:http");

for (const name of ["get", "request"]) {
  const original = http[name];
  http[name] = (options, ...rest) =>
    original(options?.createConnection && !options.agent ? { ...options, agent: http.globalAgent } : options, ...rest);
}
```

Load it in the test process, next to the proxy settings from above.

```sh
export http_proxy=http://127.0.0.1:7700 no_proxy= NO_PROXY=
export NODE_USE_ENV_PROXY=1 NODE_OPTIONS="--require $PWD/ws-proxy.cjs"
```

This was tried with `ws://` addresses only, not with `wss://`. Remove the
settings before repair.
