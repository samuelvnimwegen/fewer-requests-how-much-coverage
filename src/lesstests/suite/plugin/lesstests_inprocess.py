"""Record HTTP calls in the test process. This module also runs without the rest of lesstests."""

import base64
import contextlib
import json
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial, wraps
from importlib import import_module
from importlib.machinery import PathFinder, SourceFileLoader
from io import BufferedRandom, BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, quote_from_bytes, urlsplit
from weakref import WeakSet

import pytest

if TYPE_CHECKING or __package__:
    from .lesstests_marks import OpenedFiles, PlainIds, TestWindow, coding, private_file, sources, valid_id
else:
    PlainIds = import_module("lesstests_marks").PlainIds
    valid_id = import_module("lesstests_marks").valid_id
    coding = import_module("lesstests_marks").coding
    sources = import_module("lesstests_marks").sources
    TestWindow = import_module("lesstests_marks").TestWindow
    OpenedFiles = import_module("lesstests_marks").OpenedFiles
    private_file = import_module("lesstests_marks").private_file


@dataclass
class Request:
    """A request in dispatch order, including only bytes already available to the client."""

    owner: TestWindow | None
    method: str
    target: str
    body: bytes = b""
    status: int | None = None
    answer: bytearray = field(default_factory=bytearray)
    complete: bool = False
    sent: str = ""
    received: str = ""

    def row(self) -> dict[str, Any]:
        """Encode the same fields as a joined call.

        Returns:
            The call as a JSON object.
        """
        return {
            **({"codings": [self.sent, self.received]} if self.sent or self.received else {}),
            "test": self.owner.test if self.owner else None,
            "method": self.method,
            "target": self.target,
            "status": self.status,
            "request_body": base64.b64encode(self.body).decode("ascii"),
            "answer_body": base64.b64encode(self.answer).decode("ascii"),
        }

    def chunks(self, source: Any) -> Iterator[bytes]:
        """Copy the bytes the client reads without advancing or closing the stream early.

        Yields:
            Each original chunk.
        """
        for data in source:
            self.answer.extend(data)
            yield data
        self.complete = True

    async def async_chunks(self, source: Any) -> AsyncIterator[bytes]:
        """Observe the chunks of an asynchronous response.

        Yields:
            Each original chunk.
        """
        async for data in source:
            self.answer.extend(data)
            yield data
        self.complete = True


class Recorder:
    """Track test boundaries on each worker and combine the workers on the controller."""

    def __init__(self, config: Any, path: Path) -> None:
        """Keep requests in dispatch order until the clients finish reading their streams."""
        self.config = config
        self.capture = False
        self.apps: dict[int, Any] = {}
        self.path = path
        self.sources: dict[str, str | None] = {}
        self.opened: dict[str, str] = {}
        self._received_sources = False
        self.recorded = 0
        self.problem = ""
        self.current: TestWindow | None = None
        self.running: dict[str, TestWindow] = {}
        self.workers: dict[str, str] = {}
        self.conflict: str | None = None
        self.last: dict[str, TestWindow | None] = {}
        self.pending: set[str] = set()
        self.retried: set[str] = set()
        self.ids = PlainIds()
        # Kept apart, since a worker can end while the controller follows a test of another one.
        self.worker_ids = PlainIds()
        self.requests: list[Request] = []
        self._tornado_sockets: WeakSet[Any] = WeakSet()
        self._webtest: ContextVar[dict[str, Any] | None] = ContextVar("webtest", default=None)
        self.rows: list[dict[str, Any]] = []
        self.unowned = self.unanswered = self.incomplete = 0
        self.clients = ClientImport(
            config,
            {
                "aiohttp.test_utils": self.aiohttp,
                "httpx": self.httpx,
                "httpx2": self.httpx,
                "starlette.testclient": self.starlette,
                "werkzeug.test": self.werkzeug,
                "django.test.client": self.django,
                "channels.testing.websocket": self.channels,
                "tornado.httpserver": self.tornado_server,
                "tornado.simple_httpclient": self.tornado_client,
                "webtest.app": self.webtest,
                "ninja.testing.client": self.ninja,
                "litestar.testing.transport": self._litestar,
            },
        )

    def pytest_collection_finish(self, session: Any) -> None:
        """Hash the collected files before any test runs on this worker."""
        self.ids.learn(getattr(session, "items", []))
        if os.getenv("LESSTESTS_SOURCES") == "1" and (
            hasattr(self.config, "workerinput") or self.config.getoption("dist", default="no") == "no"
        ):
            self.sources = sources(session.items)

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Include fixture setup in this test."""
        nodeid = self.ids.name(nodeid)
        if nodeid in self.running:
            self.conflict = nodeid
        self.running[nodeid] = TestWindow(nodeid)
        if not self.last:
            self.recorded = self.running[nodeid].start_ns // 10**9
        elif nodeid in self.last:
            self.sources.pop(nodeid, None)
        self.last.setdefault(nodeid, None)
        # A controller also receives every worker's start and finish events.
        if hasattr(self.config, "workerinput") or self.config.getoption("dist", default="no") == "no":
            self.current = self.running[nodeid]

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Keep the worst outcome across all phases."""
        worker = getattr(report, "worker_id", "")
        test = self.ids.name(report.nodeid)
        if worker and self.workers.setdefault(test, worker) != worker:
            self.conflict = test
        if window := self.running.get(test):
            window.report(report)
            if report.outcome == "rerun":
                self.sources.pop(test, None)
                self.retried.add(test)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Only count attempts that finished and reported a result."""
        self.current = None
        nodeid = self.ids.name(nodeid)
        window = self.running.pop(nodeid, None)
        if window is not None and window.outcome is not None:
            self.last[nodeid] = window

    @pytest.hookimpl(optionalhook=True)
    def pytest_configure_node(self, node: Any) -> None:
        """Expect one recording even from workers that are later replaced."""
        self.pending.add(node.gateway.id)

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any) -> None:
        """Collect the rows sent by a finished xdist worker."""
        if data := (getattr(node, "workeroutput", None) or {}).get("lesstests"):
            self.pending.discard(node.gateway.id)
            self.rows.extend(data["rows"])
            self.unowned += data["unowned"]
            self.unanswered += data["unanswered"]
            self.incomplete += data["incomplete"]
            self.worker_ids.found.update(data["groups"])
            # Every worker collects the whole suite. Keep only hashes all workers agree on.
            hashes = data.get("sources", {})
            OpenedFiles.merge(self.opened, data.get("opened", {}))
            if not self._received_sources:
                self.sources = hashes.copy()
                self._received_sources = True
            else:
                for test, digest in self.sources.items():
                    if hashes.get(test) != digest:
                        self.sources[test] = None

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: Any) -> None:
        """Send worker rows or write the single recording only when every worker reported."""
        if self.pending:
            workers = ", ".join(sorted(self.pending))
            print(
                f"lesstests received no recording from worker {workers}. Output left empty. Rerun pytest.",
                file=sys.stderr,
            )
            return
        if not all(map(valid_id, self.last)):
            print("Each test id must be nonempty and fit on one line. Output left empty.", file=sys.stderr)
            session.exitstatus = session.exitstatus or pytest.ExitCode.TESTS_FAILED
            return
        if self.conflict is not None:
            print(f"Test {self.conflict!r} overlapped or ran on multiple workers. Output left empty.", file=sys.stderr)
            session.exitstatus = session.exitstatus or pytest.ExitCode.TESTS_FAILED
            return
        for request in self.requests:
            if request.status is None:
                self.unanswered += 1
                if request.owner and self.last.get(request.owner.test) is request.owner:
                    request.answer.clear()
                    self.rows.append(request.row())
            elif request.owner is None or self.last.get(request.owner.test) is not request.owner:
                self.unowned += 1
            else:
                self.incomplete += not request.complete
                self.rows.append(request.row())
        if hasattr(self.config, "workeroutput"):
            self.config.workeroutput["lesstests"] = {
                "rows": self.rows,
                "sources": self.sources,
                "opened": self.opened,
                "unowned": self.unowned,
                "unanswered": self.unanswered,
                "incomplete": self.incomplete,
                "groups": self.ids.found,
            }
            return
        plain = self.worker_ids.name
        outcomes = {plain(test): window.outcome for test, window in self.last.items() if window is not None}
        head = {"tests": list(outcomes), "outcomes": outcomes, "unowned": self.unowned, "request_count": len(self.rows)}
        # The xdist controller knows the collection size but has no local items. Before pytest 8 it has no list at all.
        items = getattr(session, "items", [])
        missing = any(item.nodeid not in self.last for item in items)
        if not items and len(self.last) < session.testscollected:
            missing = True
        if session.exitstatus not in (0, 1, 5) or self.running or missing:
            head["complete"] = False
        elif self.sources and session.exitstatus in (0, 1):
            head["sources"] = {test: self.sources.get(test) for test in outcomes}
            head["recorded"] = self.recorded
            if self.opened:
                head["opened"] = self.opened
        if self.unanswered:
            head["unanswered"] = self.unanswered
        if retried := [plain(test) for test, window in self.last.items() if window and test in self.retried]:
            head["retried"] = retried
        with private_file(self.path) as file:
            file.write(json.dumps(head) + "\n")
            file.writelines(json.dumps(row) + "\n" for row in self.rows)

        if self.capture and session.exitstatus in (0, 1):
            try:
                self._save_description()
            except (pytest.UsageError, OSError) as error:
                self.problem = f"Cannot save --openapi app. {error}"
                session.exitstatus = pytest.ExitCode.USAGE_ERROR

    @staticmethod
    def _description(app: Any) -> tuple[bytes, set[str]]:
        if app is None:
            raise pytest.UsageError("No supported app was observed. Give an OpenAPI file instead.")
        classes = {(c.__module__.split(".")[0], c.__name__) for c in type(app).__mro__}
        try:
            if ("fastapi", "FastAPI") in classes:
                spec = app.openapi()
            elif ("apiflask", "APIFlask") in classes:
                spec = app.spec
            elif ("ninja", "NinjaAPI") in classes:
                spec = app.get_openapi_schema(path_prefix="")
            elif ("litestar", "Litestar") in classes:
                spec = app.openapi_schema.to_schema()
            else:
                raise ValueError
            if not isinstance(spec, dict):
                raise ValueError
            methods = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
            operations = {
                f"{method.upper()} {path}"
                for path, item in spec["paths"].items()
                if path.startswith("/")
                for method, operation in item.items()
                if method.lower() in methods and isinstance(operation, dict)
            }
            if not operations:
                raise ValueError
            data = json.dumps(spec).encode()
        except Exception:
            raise pytest.UsageError("Could not get a description. Give an OpenAPI file instead.") from None
        if len(data) > 8 * 1024 * 1024:
            raise pytest.UsageError("The description exceeds the 8 MiB limit.")
        return data, operations

    def _save_description(self) -> None:
        if len(self.apps) > 1000:
            raise pytest.UsageError("More than 1,000 app instances. Give an OpenAPI file instead.")
        # Release each app after reading its final routes. Some frameworks cache the whole document.
        apps = iter(list(self.apps))
        data, operations = self._description(self.apps.pop(next(apps, 0), None))
        for identity in apps:
            _, other = self._description(self.apps.pop(identity))
            if difference := operations ^ other:
                raise pytest.UsageError(f"Apps disagree on {min(difference)}. Give an OpenAPI file instead.")
        path = self.path.with_name("openapi.json")
        file = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
        try:
            with file:
                file.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        """Show requests that could not be recorded in full."""
        if self.problem:
            print(f"\n{self.problem}", file=sys.stderr)
        if self.pending or self.conflict is not None:
            return
        if not self.rows and any(window and window.outcome == "passed" for window in self.last.values()):
            terminalreporter.write_line(
                "No HTTP requests recorded for the tests. The client may be unsupported, the tests may use a "
                "network port, or calls may have run outside tests or failed before a response. "
                "Check the client and the counts below. For a network API use lesstests watch and join."
            )
        terminalreporter.write_line(
            f"lesstests: {len(self.rows)} requests, {self.unowned} outside tests, {self.unanswered} unanswered, "
            f"{self.incomplete} streams not read to the end. See {self.path}"
        )
        if self.incomplete:
            terminalreporter.write_line("For Flask clients, see docs/pytest.md#unread-flask-responses")

    def start(
        self, method: str, target: str, body: bytes = b"", *, client: Any = None, attribute: str = "app"
    ) -> Request:
        """Remember the owner now, even if another test reads the response later.

        Returns:
            The request to fill in as the answer arrives.
        """
        if self.capture and self.current and len(self.apps) <= 1000:
            app = getattr(client, attribute, None)
            # Count one extra identity without retaining another app.
            self.apps.setdefault(id(app), app if len(self.apps) < 1000 else None)
        request = Request(self.current, method, target, body)
        self.requests.append(request)
        return request

    def httpx(self, patch: pytest.MonkeyPatch, httpx: Any) -> None:
        """Observe HTTPX once per transport dispatch, including each redirect."""
        if not hasattr(getattr(httpx, "ASGITransport", None), "handle_async_request"):
            return
        handle_async = httpx.ASGITransport.handle_async_request

        @wraps(handle_async)
        async def asgi(transport: Any, request: Any) -> Any:
            call = self.start(request.method, request.url.raw_path.decode("ascii"), client=transport)
            call.sent = coding(getattr(request, "headers", {}).get("Content-Encoding"))
            stream = request.stream
            sent = bytearray()

            class Upload(httpx.AsyncByteStream):
                async def __aiter__(self) -> AsyncIterator[bytes]:
                    async for data in stream:
                        sent.extend(data)
                        yield data

            if not hasattr(request, "_content") and isinstance(stream, httpx.AsyncByteStream):
                request.stream = Upload()
            try:
                response = await handle_async(transport, request)
            finally:
                request.stream = stream
                call.body = getattr(request, "_content", bytes(sent))
            call.status = response.status_code
            call.received = coding(getattr(response, "headers", {}).get("Content-Encoding"))
            # This transport has already buffered the response. Leave HTTPX's stream flags untouched.
            source = response.stream
            if isinstance(parts := getattr(source, "_body", None), (list, tuple)):
                call.answer.extend(b"".join(parts))
                call.complete = True
            else:

                class AsyncDownload(httpx.AsyncByteStream):
                    def __aiter__(self) -> AsyncIterator[bytes]:
                        return call.async_chunks(source)

                    async def aclose(self) -> None:
                        await source.aclose()

                response.stream = AsyncDownload()
            return response

        patch.setattr(httpx.ASGITransport, "handle_async_request", asgi)

        self._sync_transport(patch, httpx, getattr(httpx, "WSGITransport", None))

    def starlette(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Use the HTTPX version that Starlette itself imported."""
        if httpx := getattr(module, "httpx", None):
            self._sync_transport(patch, httpx, getattr(module, "_TestClientTransport", None))
            self.websocket_session(patch, module)

    def _litestar(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        if httpx := sys.modules.get("httpx"):
            self._sync_transport(patch, httpx, getattr(module, "TestClientTransport", None), litestar=True)
            self.websocket_session(patch, module)

    def _sync_transport(self, patch: pytest.MonkeyPatch, httpx: Any, client: Any, *, litestar: bool = False) -> None:
        if not hasattr(client, "handle_request"):
            return
        handle = client.handle_request

        @wraps(handle)
        def dispatch(transport: Any, request: Any) -> Any:
            if request.url.scheme in ("ws", "wss"):
                return handle(transport, request)
            owner = transport.client if litestar else transport
            call = self.start(request.method, request.url.raw_path.decode("ascii"), client=owner)
            call.sent = coding(getattr(request, "headers", {}).get("Content-Encoding"))
            try:
                response = handle(transport, request)
            finally:
                call.body = getattr(request, "_content", b"")
            call.status = response.status_code
            call.received = coding(getattr(response, "headers", {}).get("Content-Encoding"))
            stream = response.stream
            if isinstance(data := getattr(stream, "_stream", None), bytes):
                call.answer.extend(data)
                call.complete = True
            else:

                class Download(httpx.SyncByteStream):
                    def __iter__(self) -> Iterator[bytes]:
                        try:
                            yield from call.chunks(stream)
                        except Exception:
                            # Newer Starlette, such as 1.11, raises the app's error only here and not in handle_request.
                            call.status, call.received = None, ""
                            raise

                    def close(self) -> None:
                        stream.close()

                response.stream = Download()
            return response

        patch.setattr(client, "handle_request", dispatch)

    def websocket_session(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Record how the app answers a WebSocket request of the Starlette or Litestar test client."""
        session = getattr(module, "WebSocketTestSession", None)
        if session is None or not hasattr(session, "__enter__"):
            return
        enter = session.__enter__

        @wraps(enter)
        def connect(opened: Any) -> Any:
            scope = opened.scope
            target = scope.get("raw_path") or quote(scope["path"]).encode("ascii")
            if query := scope.get("query_string"):
                target += b"?" + query
            call = self.start("GET", target.decode("ascii"), client=getattr(opened, "client", opened))
            call.complete = True
            try:
                result = enter(opened)
            except Exception as error:
                if hasattr(error, "code"):
                    # ASGI servers answer a close before the accept with a 403.
                    call.status = getattr(error, "status_code", 403)
                    call.answer.extend(getattr(error, "content", b""))
                raise
            call.status = 101
            return result

        patch.setattr(session, "__enter__", connect)

    def environ(self, env: Any, client: Any = None, attribute: str = "app") -> Request:
        """Read a test client's prepared WSGI environment or Django ASGI scope.

        Returns:
            The request with its original query and any buffered upload.
        """
        raw = env.get("RAW_URI", "").partition("?")[0]
        if "://" in raw and not raw.startswith("/"):
            raw = urlsplit(raw).path
        if raw and not raw.startswith("/"):
            raw = "/" + raw
        if not raw:
            path = env.get("SCRIPT_NAME", "") + env.get("PATH_INFO", env.get("path", "/"))
            try:
                encoded = path.encode("latin-1")
            except UnicodeEncodeError:
                encoded = path.encode()
            raw = quote_from_bytes(encoded, safe="/:@!$&'()*+,;=")
        query = env.get("QUERY_STRING", env.get("query_string", ""))
        if isinstance(query, bytes):
            query = query.decode("latin-1")
        target = raw + ("?" + query if query else "")
        stream = env.get("wsgi.input", env.get("_body_file"))
        body = b""
        if isinstance(stream, BytesIO):
            body = stream.getvalue()[stream.tell() :]
        elif isinstance(stream, BufferedRandom):
            # Werkzeug stores large multipart uploads in a temporary file.
            with contextlib.suppress(OSError, ValueError):
                body = os.pread(stream.fileno(), os.fstat(stream.fileno()).st_size, stream.tell())
        elif isinstance(payload := getattr(stream, "_FakePayload__content", None), BytesIO):
            # Django's FakePayload starts at the end and rewinds on its first read.
            body = payload.getvalue()
        call = self.start(
            env.get("REQUEST_METHOD", env.get("method", "GET")), target, body, client=client, attribute=attribute
        )
        call.sent = coding(env.get("HTTP_CONTENT_ENCODING"))
        return call

    def webtest(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Observe one TestApp dispatch. Following a redirect dispatches another request."""
        if not hasattr(getattr(module, "TestApp", None), "do_request"):
            return
        handle = module.TestApp.do_request

        @wraps(handle)
        def dispatch(instance: Any, req: Any, *args: Any, **kwargs: Any) -> Any:
            env = req.environ
            # WebTest strips a repeated mount point before calling the WSGI app.
            script = env.get("SCRIPT_NAME", "")
            path = env.get("PATH_INFO", "")
            prepared = {**env, "PATH_INFO": path[len(script) :]} if script and path.startswith(script) else env
            call = self.environ(prepared, instance)
            active = self._webtest.set(env)
            try:
                response = handle(instance, req, *args, **kwargs)
            finally:
                self._webtest.reset(active)
            # TestApp has already decoded and buffered the response.
            call.status = response.status_int
            # WebTest allows a response whose body cannot be joined into bytes.
            with contextlib.suppress(TypeError):
                call.answer.extend(response.body)
                call.complete = True
            return response

        patch.setattr(module.TestApp, "do_request", dispatch)

    def _forwarded(self, env: Any) -> bool:
        """Recognize the same WSGI request even when an adapter copied the environment.

        Returns:
            Whether WebTest already owns this dispatch.
        """
        active = self._webtest.get()
        if active is None:
            return False
        if env is active:
            return True
        variables = active.get("paste.testing_variables")
        if variables is None or env.get("paste.testing_variables") is not variables:
            return False
        return all(
            env.get(key) == active.get(key) for key in ("REQUEST_METHOD", "SCRIPT_NAME", "PATH_INFO", "QUERY_STRING")
        )

    def werkzeug(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Observe each Flask or Werkzeug dispatch without forcing a response to buffer."""
        client = getattr(module, "Client", None)
        if client is None or not hasattr(client, "run_wsgi_app"):
            return
        handle = client.run_wsgi_app

        @wraps(handle)
        def dispatch(instance: Any, environ: Any, buffered: bool = False) -> Any:
            if self._forwarded(environ):
                return handle(instance, environ, buffered=buffered)
            call = self.environ(environ, instance, "application")
            source, status, headers = handle(instance, environ, buffered=buffered)
            call.status = int(status.split()[0])
            if hasattr(headers, "get"):
                call.received = coding(headers.get("Content-Encoding"))
            if isinstance(source, (list, tuple)):
                call.answer.extend(b"".join(source))
                call.complete = True
                return source, status, headers

            class Download:
                def __init__(self) -> None:
                    self.parts = call.chunks(source)
                    if hasattr(source, "close"):
                        self.close = source.close

                def __iter__(self) -> Iterator[bytes]:
                    return self

                def __next__(self) -> bytes:
                    return next(self.parts)

            return Download(), status, headers

        patch.setattr(client, "run_wsgi_app", dispatch)

    def django(self, patch: pytest.MonkeyPatch, client: Any) -> None:
        """Observe Django and REST framework at the handler, before redirect processing."""
        if not hasattr(client, "ClientHandler"):
            return
        handle = client.ClientHandler.__call__

        def observe(call: Request, response: Any) -> Any:
            call.status = response.status_code
            call.received = coding(getattr(response, "headers", {}).get("Content-Encoding"))
            response._lesstests_call = call
            if response.streaming:
                wrap = call.async_chunks if getattr(response, "is_async", False) else call.chunks
                response.streaming_content = wrap(response.streaming_content)
            else:
                call.answer.extend(response.content)
                call.complete = True
            return response

        @wraps(handle)
        def dispatch(handler: Any, environ: Any) -> Any:
            if self._forwarded(environ):
                return handle(handler, environ)
            return observe(self.environ(environ), handle(handler, environ))

        patch.setattr(client.ClientHandler, "__call__", dispatch)
        if hasattr(client, "AsyncClientHandler"):
            handle_async = client.AsyncClientHandler.__call__

            @wraps(handle_async)
            async def dispatch_async(handler: Any, scope: Any) -> Any:
                return observe(self.environ(scope), await handle_async(handler, scope))

            patch.setattr(client.AsyncClientHandler, "__call__", dispatch_async)

        if check := getattr(getattr(client, "ClientMixin", None), "check_exception", None):

            @wraps(check)
            def check_exception(used: Any, response: Any) -> None:
                call = vars(response).pop("_lesstests_call", None)
                try:
                    check(used, response)
                except Exception:
                    # Django makes a 500 of the view's error first. The test never gets that answer.
                    if call:
                        call.status, call.received = None, ""
                    raise

            patch.setattr(client.ClientMixin, "check_exception", check_exception)

    def channels(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Record how the app answers a WebSocket request of the Django Channels communicator."""
        communicator = getattr(module, "WebsocketCommunicator", None)
        if communicator is None or not hasattr(communicator, "connect"):
            return
        connect = communicator.connect

        @wraps(connect)
        async def dispatch(opened: Any, *args: Any, **kwargs: Any) -> Any:
            target = quote(opened.scope["path"])
            if query := opened.scope.get("query_string"):
                target += f"?{query.decode('latin-1')}"
            call = self.start("GET", target)
            call.complete = True
            result = await connect(opened, *args, **kwargs)
            # ASGI servers answer a close before the accept with a 403.
            call.status = 101 if result[0] else 403
            return result

        patch.setattr(communicator, "connect", dispatch)

    def aiohttp(self, patch: pytest.MonkeyPatch, utils: Any) -> None:
        """Observe only servers started by aiohttp test utilities, whatever port they received."""
        protocol = import_module("aiohttp.web_protocol").RequestHandler
        reader = import_module("aiohttp.streams").StreamReader
        start = utils.BaseTestServer.start_server
        handle = protocol._handle_request
        feed = reader.feed_data
        servers: WeakSet[Any] = WeakSet()
        uploads: dict[int, bytearray] = {}

        @wraps(start)
        async def start_server(server: Any, *args: Any, **kwargs: Any) -> None:
            await start(server, *args, **kwargs)
            servers.add(server.runner.server)

        @wraps(feed)
        def feed_data(stream: Any, data: bytes, *args: Any, **kwargs: Any) -> Any:
            result = feed(stream, data, *args, **kwargs)
            if (body := uploads.get(id(stream))) is not None:
                body.extend(data)
            return result

        @wraps(handle)
        async def dispatch(connection: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
            if connection._manager not in servers:
                return await handle(connection, request, *args, **kwargs)
            call = self.start(request.method, request.raw_path)
            if request.headers.get("Upgrade", "").lower() == "websocket":
                # The handler can still run when the recording ends. A refusal changes this below.
                call.status, call.complete = 101, True
            stream = request.content
            # The parser can deliver some or all of the upload before the handler starts.
            body = bytearray(b"".join(getattr(stream, "_buffer", ())))
            if not stream.is_eof():
                uploads[id(stream)] = body
            writer = request.writer
            original = writer._on_chunk_sent

            async def sent(chunk: bytes) -> None:
                if original is not None:
                    await original(chunk)
                call.answer.extend(chunk)

            writer._on_chunk_sent = sent
            try:
                response, reset = await handle(connection, request, *args, **kwargs)
            finally:
                writer._on_chunk_sent = original
                uploads.pop(id(stream), None)
                call.body = bytes(body)
            call.status = response.status
            if call.status == 101:
                call.body = b""
                call.answer.clear()

            # A sendfile transfer can bypass the writer's callback entirely.
            expected = getattr(response, "content_length", None)
            empty = call.method == "HEAD" or call.status in (204, 304)
            call.complete = not reset and (empty or not expected or len(call.answer) == expected)
            return response, reset

        patch.setattr(utils.BaseTestServer, "start_server", start_server)
        patch.setattr(reader, "feed_data", feed_data)
        patch.setattr(protocol, "_handle_request", dispatch)

    def tornado_server(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Remember the sockets of Tornado HTTP servers in this process."""
        add = module.HTTPServer.add_sockets

        @wraps(add)
        def listen(server: Any, sockets: Any) -> None:
            add(server, sockets)
            self._tornado_sockets.update(server._sockets.values())

        patch.setattr(module.HTTPServer, "add_sockets", listen)

    def _tornado_target(self, url: str) -> str | None:
        try:
            parts = urlsplit(url)
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return None
        if parts.scheme not in ("http", "https") or parts.hostname not in ("localhost", "127.0.0.1", "::1"):
            return None
        for sock in self._tornado_sockets:
            try:
                address = sock.getsockname()
            except OSError:
                continue
            if not isinstance(address, tuple) or address[1] != port:
                continue
            # A different service can use the same port on another local address.
            ipv4 = parts.hostname != "::1" and address[0] in ("127.0.0.1", "0.0.0.0")
            ipv6 = parts.hostname != "127.0.0.1" and address[0] in ("::1", "::")
            if ipv4 or ipv6:
                return (parts.path or "/") + ("?" + parts.query if parts.query else "")
        return None

    def tornado_client(self, patch: pytest.MonkeyPatch, module: Any) -> None:
        """Observe each simple client connection before Tornado drops redirect and streamed bodies."""
        connection = getattr(module, "_HTTPConnection", None)
        if connection is None or not all(hasattr(connection, name) for name in ("run", "data_received", "finish")):
            return
        run = connection.run
        receive = connection.data_received
        finish = connection.finish

        @wraps(run)
        async def dispatch(client: Any) -> None:
            request = client.request
            if (target := self._tornado_target(request.url)) is None:
                return await run(client)
            call = self.start(request.method, target, request.body or b"")
            client._lesstests_call = call

            # Only WebSocket connections have no HTTP client. They never finish as a request.
            if client.client is None and (received := getattr(client, "headers_received", None)):

                async def answered(line: Any, headers: Any) -> None:
                    if line.code == 101:
                        call.status, call.complete = 101, True
                    await received(line, headers)

                client.headers_received = answered
            producer = request.body_producer
            if producer is None:
                return await run(client)
            body = bytearray()

            def upload(write: Any) -> Any:
                def send(chunk: bytes) -> Any:
                    result = write(chunk)
                    body.extend(chunk)
                    return result

                return producer(send)

            # This is the per-dispatch proxy, so a shared HTTPRequest stays unchanged.
            request.body_producer = upload
            try:
                await run(client)
            finally:
                request.body_producer = producer
                call.body = bytes(body)

        @wraps(receive)
        def data_received(client: Any, chunk: bytes) -> Any:
            if call := getattr(client, "_lesstests_call", None):
                call.answer.extend(chunk)
            return receive(client, chunk)

        @wraps(finish)
        def complete(client: Any) -> None:
            if call := getattr(client, "_lesstests_call", None):
                call.status = client.code
                call.complete = True
            return finish(client)

        patch.setattr(connection, "run", dispatch)
        patch.setattr(connection, "data_received", data_received)
        patch.setattr(connection, "finish", complete)

    def ninja(self, patch: pytest.MonkeyPatch, client: Any) -> None:
        """Observe Django Ninja after routing, when the client has built the request."""
        if not hasattr(getattr(client, "TestClient", None), "_call"):
            return
        handle = client.TestClient._call

        def begin(instance: Any, request: Any) -> Request:
            target = request.path
            if not target.startswith("/"):
                target = "/" + target
            if "?" not in target and request.GET and hasattr(request.GET, "urlencode"):
                target += "?" + request.GET.urlencode()
            body = request.body
            if not body and request.POST and hasattr(request.POST, "urlencode"):
                body = request.POST.urlencode()
            if isinstance(body, str):
                body = body.encode()
            return self.start(
                request.method,
                target,
                body if isinstance(body, bytes) else b"",
                client=instance,
                attribute="router_or_app",
            )

        def finish(call: Request, response: Any) -> Any:
            call.status = response.status_code
            call.received = coding(getattr(response, "headers", {}).get("Content-Encoding"))
            # NinjaResponse already consumed any stream, including async response chunks.
            call.answer.extend(response.content)
            call.complete = True
            return response

        @wraps(handle)
        def dispatch(instance: Any, func: Any, request: Any, kwargs: Any) -> Any:
            return finish(begin(instance, request), handle(instance, func, request, kwargs))

        patch.setattr(client.TestClient, "_call", dispatch)
        if hasattr(getattr(client, "TestAsyncClient", None), "_call"):
            handle_async = client.TestAsyncClient._call

            @wraps(handle_async)
            async def dispatch_async(instance: Any, func: Any, request: Any, kwargs: Any) -> Any:
                return finish(begin(instance, request), await handle_async(instance, func, request, kwargs))

            patch.setattr(client.TestAsyncClient, "_call", dispatch_async)


class ClientImport:
    """Observe supported clients only when the suite loads them."""

    def __init__(self, config: Any, clients: dict[str, Callable[..., None]]) -> None:
        """Attach to clients already in use and watch for later imports."""
        self.clients = clients
        self.loaded: dict[str, Any] = {}
        self.patch = pytest.MonkeyPatch()
        config.add_cleanup(self.patch.undo)
        self.refresh()
        # Pytest can load a client itself before the normal path finder sees it.
        rewrite = getattr(config.pluginmanager, "rewrite_hook", None)
        if hasattr(rewrite, "exec_module"):
            self._watch(rewrite)
        if PathFinder in sys.meta_path:
            sys.meta_path.insert(sys.meta_path.index(PathFinder), self)
            config.add_cleanup(lambda: sys.meta_path.remove(self))

    def refresh(self) -> None:
        """Include clients that conftest put directly in sys.modules."""
        for name in self.clients:
            module = sys.modules.get(name)
            if module is not None and module is not self.loaded.get(name):
                self._attach(name, module)

    def _attach(self, name: str, module: Any) -> None:
        self.clients[name](self.patch, module)
        self.loaded[name] = module

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        """Attach the recorder after Python executes the client module.

        Returns:
            The original module spec, or None to continue normal lookup.
        """
        if fullname not in self.clients:
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is not None and isinstance(spec.loader, SourceFileLoader):
            self._watch(spec.loader)
        return spec

    def _watch(self, loader: Any) -> None:
        execute = loader.exec_module

        @wraps(execute)
        def load(module: Any) -> None:
            name = module.__name__
            execute(module)
            if name in self.clients:
                self._attach(name, module)

        self.patch.setattr(loader, "exec_module", load)


class WebSocketOpens:
    """Note each WebSocket of a client that can go around a proxy. `join` compares them with the recorded ones."""

    def __init__(self, config: Any, note: Callable[[str], None]) -> None:
        """Watch the clients that ignore the proxy settings, always or by an option."""
        self.note = note
        clients = {
            "aiohttp.client": ("ClientSession", "_ws_connect", self._aiohttp),
            "tornado.websocket": ("WebSocketClientConnection", "__init__", lambda _, request, *__, **___: request.url),
            "websockets.client": ("ClientProtocol", "__init__", self._websockets),
            "websockets.legacy.client": ("WebSocketClientProtocol", "handshake", self._websockets),
        }
        ClientImport(config, {name: partial(self._observe, *place) for name, place in clients.items()})

    @staticmethod
    def _aiohttp(session: Any, url: Any, *_: Any, **options: Any) -> str:
        url = session._build_url(url)
        return str(url.extend_query(params) if (params := options.get("params")) else url)

    @staticmethod
    def _websockets(_: Any, uri: Any, *__: Any, **___: Any) -> str:
        return uri.resource_name

    def _observe(
        self, name: str, method: str, address: Callable[..., str], patch: pytest.MonkeyPatch, module: Any
    ) -> None:
        owner = getattr(module, name, None)
        if owner is None or not hasattr(owner, method):
            return
        connect = getattr(owner, method)

        @wraps(connect)
        def opened(*args: Any, **kwargs: Any) -> Any:
            target = ""

            # An address that cannot be read matches no recorded call, so its test stays in every pick.
            with contextlib.suppress(Exception):
                url = urlsplit(address(*args, **kwargs))
                target = (url.path or "/") + (f"?{url.query}" if url.query else "")
            self.note(target)
            return connect(*args, **kwargs)

        patch.setattr(owner, method, opened)


def install(config: Any, output: str) -> None:
    """Install only the optional clients present in this test environment.

    Raises:
        UsageError: If the output paths conflict or the suite file cannot be created.
    """
    capture = config.getoption("--lesstests-openapi", default=False)
    if capture and (hasattr(config, "workerinput") or config.getoption("numprocesses", default=0)):
        raise pytest.UsageError("--openapi app requires serial pytest. Disable xdist with -n 0.")
    if config.getoption("dist", default="no") == "each":
        raise pytest.UsageError("Disable xdist --dist=each. It repeats every test on every worker.")
    path = Path(output).resolve()
    marks = config.getoption("--lesstests-marks")
    if marks and Path(marks).resolve() == path:
        raise pytest.UsageError("Choose different files for --lesstests-marks and --lesstests-in-process.")
    # Only at configuration time does xdist identify the workers that must not open the output.
    if not hasattr(config, "workerinput"):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            private_file(path).close()
        except OSError as error:
            raise pytest.UsageError(f"Cannot write --lesstests-in-process file: {error}") from error
    if recorder := config.pluginmanager.getplugin("lesstests-in-process"):
        # The initial conftest may have changed the working directory.
        recorder.path = path
        recorder.clients.refresh()
    else:
        observe(config, path)
    if capture:
        recorder = config.pluginmanager.getplugin("lesstests-in-process")
        recorder.capture = True


def observe(config: Any, path: Path) -> None:
    """Attach the client hooks without opening the shared output file."""
    recorder = Recorder(config, path)
    recorder.opened = OpenedFiles.of(config)
    config.pluginmanager.register(recorder, "lesstests-in-process")
