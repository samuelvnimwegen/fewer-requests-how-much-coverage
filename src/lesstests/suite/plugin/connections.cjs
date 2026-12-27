// Let a part of a suite end when only connections stay open. A file can close its database in a hook that a runner
// skips when no test of the file runs, and then Node waits forever. Work that can still fail keeps Node alive.
const { subscribe } = require("node:diagnostics_channel");
const fs = require("node:fs");
const net = require("node:net");
const later = setTimeout;
const LIMIT = 30;

const part = !!(process.env.LESSTESTS_FILE || process.env.LESSTESTS_DAILY);
// The requests that still wait for their answer or its body.
const requests = new Set();
const clients = new Set();
let seconds = 0, told = false, before = Infinity, started = false;

if (part && subscribe) {
  // Not every Node 20 and 22 has the first event. The second comes when the request is complete.
  for (const name of ["created", "start"]) subscribe("http.client.request." + name, ({ request }) => {
    if (requests.has(request)) return;
    requests.add(request);
    request.once("close", () => requests.delete(request));
  });
  // An open WebSocket is a connection and no request.
  subscribe("undici:request:create", ({ request }) => request.upgrade || requests.add(request));
  for (const end of ["trailers", "error"]) subscribe("undici:request:" + end, ({ request }) => requests.delete(request));
}

// Give the reason why nobody can tell if a late failure was missed.
function unproven() {
  if (seconds > LIMIT) return `Work of the picked tests still runs ${LIMIT} seconds after the last one. Stop it in a hook.`;
  if ([...clients].some(client => !client.destroyed)) {
    return "The picked tests leave a client connection open. A late answer could still fail a test, so this run does not count.";
  }
}

// Another test file starts, so its connections are still needed.
function hold() {
  before = Infinity;
}

// Call this after the last hook of a file. Jest and Mocha both add an exit listener when they are done, also with the
// global teardown. Before that every connection stays as it is.
function release() {
  before = process.listenerCount("exit");
  if (!part || started) return;
  started = true;
  (function look() {
    later(() => {
      if (process.listenerCount("exit") <= before) seconds = 0;
      else if (++seconds > LIMIT) process.exit(1);
      else if (!requests.size) {
        // Node may drop this private function one day. Then an open connection makes the run wait.
        const handles = process._getActiveHandles?.() ?? [];

        // A child process also has sockets, but without an address. Its last output must still arrive.
        for (const item of handles.filter(item => item instanceof net.Server || item.remoteAddress)) {
          if (item instanceof net.Server || item.server) {
            if (!told) console.error("The picked tests leave a server open. Node does not wait for it.");
            told = true;
          } else {
            // Node itself lets go of an idle HTTP connection. Any other client, such as a database, can still get an
            // answer. A pool can close it later, and then Node waits for the end.
            if (item.writableEnded) continue;
            if (!clients.has(item)) item.once("finish", () => item.ref());
            clients.add(item);
          }
          item.unref();
        }
      }
      look();
    }, 1000).unref();
  })();
}

// Take back the results that do not count. A red test does count.
function discard(reason) {
  console.error(reason);
  process.exitCode ||= 1;
  const marks = process.env.LESSTESTS_MARKS;
  const rows = fs.readFileSync(marks, "utf8").split("\n").filter(Boolean).map(line => JSON.parse(line));

  // The first attempt of a retried test also failed. Only its last one tells that the test is red.
  if ([...new Map(rows.map(row => [row.test, row.outcome])).values()].includes("failed")) return;

  // Without results repair looks for the dropped test that stops the work. A daily run has to fail.
  fs.writeFileSync(marks, process.env.LESSTESTS_DAILY ? JSON.stringify({ error: reason }) + "\n" : "");
}

function guard() {
  if (!part) return;

  // Mocha throws a late error again, and then Node ends without an exit event.
  process.on("uncaughtExceptionMonitor", () => {
    if (before < Infinity) discard("Work of the picked tests failed after the last one.");
  });
  process.on("exit", () => {
    const reason = unproven();
    if (reason) discard(reason);
  });
}

module.exports = { hold, release, guard };
