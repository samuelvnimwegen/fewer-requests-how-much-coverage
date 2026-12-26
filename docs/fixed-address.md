# My tests have a fixed address

Leave the plain HTTP URL in your tests. If the API chooses a free port, find
that port before starting `watch` or set the server port yourself. Here it is 7701.

```sh
lesstests watch --listen 7700 --upstream 127.0.0.1:7701 --out run
```

In another terminal, keep your [usual test marks](any-suite.md) and set the
proxy for the test process only. In this Linux example, clearing both forms
of `no_proxy` makes sure localhost goes through the proxy.

```sh
http_proxy=http://127.0.0.1:7700 no_proxy= NO_PROXY= \
  python -m pytest -p lesstests.suite.plugin --lesstests-marks run/marks.jsonl
```

| Client | Setting that worked for localhost and 127.0.0.1 |
|---|---|
| Requests, HTTPX, urllib, Axios on Node and curl | Use the variables above. curl needs lowercase `http_proxy`. |
| aiohttp | The same variables work only if the session trusts the environment with `trust_env=True`. |
| Node fetch (22.23.5) | Add `NODE_USE_ENV_PROXY=1` to those variables. |
| Java HttpClient, HttpURLConnection and OkHttp | Use `-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts=` in the test JVM. The last option clears the local bypass. |
| Apache HttpClient 4 and 5 | The Java options worked with `HttpClients.createSystem()`. `createDefault()` ignored them. |
| Netty | Point the application's `HttpProxyHandler` at `127.0.0.1:7700`. Netty alone ignored the Java options. |

Use this only for tests that call one API. The proxy sends every request to
`--upstream`, even if the client names a different host. Node fetch and Netty
can send CONNECT for plain HTTP. A TLS handshake is refused and counts as
unanswered. Stop `watch` with Ctrl+C, run `lesstests join --run run` and check
the request count against the API log. Remove the proxy settings before repair.
