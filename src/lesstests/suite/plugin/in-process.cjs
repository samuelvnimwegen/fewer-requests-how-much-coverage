const dc = require("node:diagnostics_channel");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const { performance } = require("node:perf_hooks");
const { setTimeout, clearTimeout } = require("node:timers");
const { AsyncLocalStorage, AsyncResource } = require("node:async_hooks");

const uploadWait = 250;
const serving = new AsyncLocalStorage();

// Mocha can construct the app before it constructs its reporter.
function initialize({ fastify }) {
  // An injection callback runs on the handler's next tick. Restore its caller's context.
  const inject = fastify.inject;
  fastify.inject = function (options, callback) {
    if (typeof callback === "function") return inject.call(this, options, AsyncResource.bind(callback));
    const result = inject.apply(this, arguments);
    if (typeof result?.end === "function") {
      const end = result.end;
      result.end = function (cb) {
        return typeof cb === "function" ? end.call(this, AsyncResource.bind(cb)) : end.apply(this, arguments);
      };
    }
    return result;
  };
  fastify.addHook("onRequest", (req, reply, next) => {
    if (req.raw.isLightMyRequest) serving.run(true, next);
    else next();
  });
}
dc.subscribe("fastify.initialization", initialize);

function copy(stream, name, chunks) {
  const original = stream[name];
  stream[name] = function (data, encoding) {
    if (typeof data === "string" || ArrayBuffer.isView(data)) {
      chunks.push(Buffer.from(data, typeof encoding === "string" ? encoding : undefined));
    }
    return original.apply(this, arguments);
  };
}

exports.outside = callback => serving.run(undefined, callback);

exports.start = function (now) {
  const subscriptions = [];
  const sockets = new Map();
  const direct = new Set();
  const fetches = new WeakMap();
  const pending = new Set();
  const output = process.env.LESSTESTS_EXCHANGES;
  const waiting = new Set();
  function flush() {
    for (const publish of waiting) publish();
  }
  function observe(name, handler) {
    dc.subscribe(name, handler);
    subscriptions.push(() => dc.unsubscribe(name, handler));
  }
  observe("lesstests.fetch", call => {
    if (!serving.getStore()) call.record = record;
  });
  function record(request, invoke) {
    const url = new URL(request.url);
    const row = { ns: now(), method: request.method, target: url.pathname + url.search };
    const readers = new Set();
    let timer, deadline;
    function finish(error) {
      if (!pending.has(finish) || timer) return;
      // Preserve a synchronous throw or rejection while the clone finishes in the background.
      if (row.request_body === undefined && !row.incomplete_upload) {
        deadline = performance.now() + uploadWait;
        waiting.add(publish);
        timer = setTimeout(publish, uploadWait);
        upload.then(() => publish(error));
      } else publish(error);
    }
    function publish(error) {
      if (!pending.delete(finish)) return;
      clearTimeout(timer);
      waiting.delete(publish);
      if (!waiting.size) process.off("exit", flush);
      for (const reader of readers) reader.cancel().catch(() => {});
      if (row.request_body === undefined) row.incomplete_upload = true;
      if (!row.status) row.error = error || "No HTTP response from fetch handler";
      else if (row.answer_body === undefined) {
        if (row.incomplete_upload) row.incomplete = true;
        else row.error = error || "Incomplete fetch answer";
      }
      fs.appendFileSync(output, JSON.stringify(row) + "\n", { mode: 0o600 });
    }
    async function body(message) {
      if (!message.body) return "";
      const reader = message.clone().body.getReader();
      readers.add(reader);
      const chunks = [];
      try {
        while (true) {
          // A stream of immediately resolved reads can starve the timer.
          if (timer && performance.now() >= deadline) return publish();
          const { value, done } = await reader.read();
          if (done) return Buffer.concat(chunks).toString("base64");
          chunks.push(Buffer.from(value));
        }
      } finally {
        readers.delete(reader);
      }
    }
    pending.add(finish);
    const upload = body(request).then(sent => {
      row.request_body = sent;
    }, () => { row.incomplete_upload = true; });
    function answered(response) {
      if (!pending.has(finish)) return;
      if (!response?.status) return finish("No HTTP response from fetch handler");
      row.status = response.status;
      body(response).then(received => {
        row.answer_body = received;
        finish();
      }, () => finish("Incomplete fetch answer"));
    }
    let result;
    try {
      result = serving.run(true, invoke);
    } catch (error) {
      finish("Fetch handler threw");
      throw error;
    }
    if (typeof result?.then === "function") {
      return result.then(response => {
        answered(response);
        return response;
      }, error => {
        finish("Fetch handler rejected");
        throw error;
      });
    }
    answered(result);
    return result;
  }

  // Match each HTTP/1 request from this worker to the receiving socket, including reuse.
  function sent(socket, call) {
    if (!socket.localPort || !socket.remotePort) return;
    const key = socket.localPort + ":" + socket.remotePort;
    if (!sockets.has(key)) {
      sockets.set(key, []);
      socket.once("close", () => sockets.delete(key));
    }
    sockets.get(key).push(call);
  }
  // A test can write HTTP to a plain socket. No client event tells about such a request.
  observe("net.client.socket", ({ socket }) => {
    if (serving.getStore()) return;
    socket.once("connect", () => {
      const key = socket.localPort + ":" + socket.remotePort;
      direct.add(key);
      socket.once("close", () => direct.delete(key));
    });
  });
  observe("http.client.request.created", ({ request }) => {
    // The app's own call can reuse a test's connection, so it takes a place in the queue too.
    const call = serving.getStore() ? undefined : { ns: now(), upload: [], request };
    if (call) {
      // Servers can reject an upload without reading any of it.
      copy(request, "write", call.upload);
      copy(request, "end", call.upload);
    }
    request.once("socket", socket => {
      if (socket.connecting) socket.once("connect", () => sent(socket, call));
      else sent(socket, call);
    });
  });
  observe("undici:request:create", ({ request }) => {
    if (!serving.getStore()) fetches.set(request, { ns: now() });
  });
  observe("undici:client:sendHeaders", ({ request, socket }) => sent(socket, fetches.get(request)));

  // The parser calls the handler and emits body events in the server's async context.
  observe("http.server.request.start", () => serving.enterWith(true));
  observe("http.server.response.created", ({ request, response }) => {
    const injected = request.isLightMyRequest;
    const socket = request.socket;
    const key = socket?.remotePort + ":" + socket?.localPort;
    const calls = sockets.get(key);
    const call = injected ? !serving.getStore() && { ns: now() }
      : calls?.length ? calls.shift() : direct.has(key) && { ns: now() };
    if (!call) return;
    const { ns, upload = [] } = call;
    const row = { ns, method: request.method, target: request.url };
    const answer = [];
    const payload = request._lightMyRequest?.payload;
    if (injected && (!payload || Buffer.isBuffer(payload) || typeof payload === "string")) {
      if (payload) upload.push(Buffer.from(payload));
    } else if (!call.upload) {
      // Observe bytes before decoding. A data listener would put the stream into flowing mode.
      copy(request, "push", upload);
    }
    copy(response, "write", answer);
    // LightMyRequest ends with a call to its own write method.
    if (!injected) copy(response, "end", answer);
    function finish(error) {
      if (!pending.delete(finish)) return;
      const complete = injected ? !payload?.read || request.readableEnded :
        call.request ? call.request.writableEnded : request.complete;
      if (complete) row.request_body = Buffer.concat(upload).toString("base64");
      else row.incomplete_upload = true;
      if (error) row.error = error;
      else {
        row.status = response.statusCode;
        row.answer_body = response._hasBody ? Buffer.concat(answer).toString("base64") : "";
      }
      fs.appendFileSync(output, JSON.stringify(row) + "\n", { mode: 0o600 });
    }
    pending.add(finish);
    response.once("close", () => finish("Response closed early"));
    response.once("finish", () => finish());
  });

  // A WebSocket request gets no response object. The server writes its answer straight to the socket.
  function upgraded(request, socket) {
    const call = sockets.get(socket.remotePort + ":" + socket.localPort)?.shift();
    if (!call) return;
    const row = { ns: call.ns, method: request.method, target: request.url, request_body: "" };
    const { write, end } = socket;
    const answer = [];
    function finish(error = "Connection closed before the WebSocket answer") {
      if (!pending.delete(finish)) return;
      Object.assign(socket, { write, end });
      const text = Buffer.concat(answer).toString("latin1");
      const head = /^HTTP\/1\.\d (\d{3})[^]*?\r\n\r\n/.exec(text);
      if (head) {
        row.status = Number(head[1]);

        // After a 101 come the messages, which are no HTTP.
        const body = row.status === 101 ? "" : text.slice(head[0].length);
        row.answer_body = Buffer.from(body, "latin1").toString("base64");
      } else row.error = error;
      fs.appendFileSync(output, JSON.stringify(row) + "\n", { mode: 0o600 });
    }
    function watch(original) {
      return function (data, encoding) {
        if (typeof data === "string" || ArrayBuffer.isView(data)) {
          answer.push(Buffer.from(data, typeof encoding === "string" ? encoding : undefined));
        }
        if (/^HTTP\/1\.\d 101 [^]*\r\n\r\n/.test(Buffer.concat(answer).toString("latin1"))) finish();
        return original.apply(this, arguments);
      };
    }
    pending.add(finish);
    Object.assign(socket, { write: watch(write), end: watch(end) });
    socket.once("close", () => finish());
  }
  for (const { prototype } of [http.Server, https.Server]) {
    const emit = prototype.emit;
    prototype.emit = function (name, request, socket) {
      if (name !== "upgrade") return emit.apply(this, arguments);
      upgraded(request, socket);
      return serving.run(true, () => emit.apply(this, arguments));
    };
    subscriptions.push(() => { prototype.emit = emit; });
  }
  return () => {
    for (const unsubscribe of subscriptions) unsubscribe();
    for (const finish of pending) finish("Request still open at the end of the run");
    // A runner can force an exit before the last clone or its timer settles.
    if (waiting.size) process.once("exit", flush);
  };
};
