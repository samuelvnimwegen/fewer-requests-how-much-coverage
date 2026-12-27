const test = require("node:test");
const { registerHooks } = require("node:module");
const { pathToFileURL } = require("node:url");
const { AsyncLocalStorage } = require("node:async_hooks");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { format } = require("node:util");
const Marks = require("./marks.cjs");
const later = setTimeout;
// A test file can replace these two.
const exit = process.exit.bind(process);
const print = process.stderr.write.bind(process.stderr);

if (!registerHooks) throw Error("Use Node 22.18 or newer for node:test");
const file = process.argv[2];
const marks = new Marks();
const scope = new AsyncLocalStorage();
const label = path.relative(process.cwd(), file);
const root = { id: "node#" + encodeURIComponent(label), children: [] };
const stack = [root];
let invalid;
let loaded = false;
let complete = false;
process.on("exit", () => {
  if (complete) return;
  process.exitCode = 2;
  // An exit handler of the file runs later and can change the code. A picked list already shows what is missing.
  const row = JSON.stringify({ error: label + " stopped before its tests ended." });
  if (!marks.pick) fs.appendFileSync(process.env.LESSTESTS_MARKS, row + "\n", { mode: 0o600 });
});
const selected = new Set();
for (const id of marks.pick || []) {
  const parts = id.split("/");
  while (parts.length) {
    selected.add(parts.join("/"));
    parts.pop();
  }
}

// The requests of a picked list that still wait for their answer or its body.
const requests = new Set();
if (marks.pick) {
  const { subscribe } = require("node:diagnostics_channel");
  subscribe("http.client.request.created", ({ request }) => {
    requests.add(request);
    request.once("close", () => requests.delete(request));
  });
  // An open WebSocket is a connection and no request.
  subscribe("undici:request:create", ({ request }) => request.upgrade || requests.add(request));
  for (const end of ["trailers", "error"]) subscribe("undici:request:" + end, ({ request }) => requests.delete(request));
}

function reject(message) {
  // Node can swallow the first error. A later one is only a result of it.
  invalid ??= Error(message);
  throw invalid;
}

// Assign ids at registration, before a skipped sibling can change the numbering.
function wrap(register, suite = false) {
  return function (name, options, body) {
    if (typeof name !== "string") reject("Give each node:test test and suite a name");
    if (typeof options === "function") [options, body] = [{}, options];
    if (options?.concurrency && options.concurrency !== 1) reject("Turn off node:test concurrency");
    if (options?.only) reject("Remove node:test only filters");
    const parent = scope.getStore() || root;
    parent.counts ??= new Map();
    const count = (parent.counts.get(name) || 0) + 1;
    parent.counts.set(name, count);
    const id = parent.id + "/" + encodeURIComponent(name) + "@" + count;
    if (marks.pick && !selected.has(id)) return Promise.resolve();
    const item = { id, name, children: [], suite };
    parent.children.push(item);
    parent.suite = true;
    // Keep the callback's arity so Node still handles completion callbacks.
    const fn = body && new Proxy(body, {
      apply(target, self, args) {
        item.ran = true;
        const [t] = args;
        if (t.test) t.test = wrap(t.test.bind(t));
        return scope.run(item, () => Reflect.apply(target, self, args));
      },
    });
    return register(name, options || {}, fn);
  };
}

function api(original, suite) {
  const fn = wrap(original, suite);
  fn.skip = wrap(original.skip, suite);
  fn.todo = wrap(original.todo, suite);
  fn.only = () => reject("Remove node:test only filters");
  return fn;
}

// Give CommonJS and ES modules the same registration functions in this worker.
module.exports = api(test, false);
module.exports.test = module.exports;
module.exports.it = api(test.it, false);
module.exports.suite = module.exports.describe = api(test.describe, true);
module.exports.after = test.after;
module.exports.before = test.before;
module.exports.beforeEach = test.beforeEach;
module.exports.afterEach = test.afterEach;
module.exports.mock = test.mock;
module.exports.assert = test.assert;
module.exports.snapshot = test.snapshot;
registerHooks({
  resolve(specifier, context, next) {
    if (specifier === "node:test") return { url: pathToFileURL(__filename).href, shortCircuit: true };
    return next(specifier, context);
  },
});

// The worker emits dequeue before hooks and complete after cleanup. Parent
// windows extend the first and last leaf, never forming an overlapping test.
test.run({ files: [], isolation: "none", concurrency: 1, async setup(stream) {
  marks.enter(root);
  let cleanupFailed = false;
  const reported = new Set();

  // A part can leave out the hook that closes a connection, and then Node waits forever. A second after the last
  // hook, open connections stop keeping Node alive. All other work and open requests still do, so a late failure counts.
  const release = () => later(() => {
    const idle = !requests.size && (invalid || stack.length === 1 && !root.children.length);
    // A child process also has sockets, but without an address. Their last output must still arrive.
    // Node may drop this private function one day. Then an open connection makes the run wait.
    const handles = idle && process._getActiveHandles?.() || [];
    const open = handles.filter(item => item instanceof net.Server || item.remoteAddress);
    for (const item of open) item.unref();
    // Node itself lets go of an idle HTTP connection. Any other client, such as a database, can still get an answer.
    const client = open.some(item => !(item instanceof net.Server || item.server));
    const reason = `The picked tests of ${label} leave a ${client ? "client connection" : "server"} open.`;
    if (client) invalid ??= Error(reason + " A late answer could still fail a test, so this run does not count.");
    else if (open.length && !told) console.error(reason + " Node does not wait for it.");
    told ||= open.length;
    release();
  }, 1000).unref();
  let told = 0;

  // A file hook can fail without a matching test:complete.
  stream.on("test:fail", data => {
    if (data.todo !== undefined || reported.has(data.details.error)) return;
    cleanupFailed = true;
    process.exitCode = 1;
    console.error(data.name, data.details.error);
    // Then Node skips the last hook.
    if (marks.pick) release();
  });
  stream.on("test:dequeue", data => {
    const item = stack.at(-1).children.shift();
    if (stack.length !== data.nesting + 1 || item?.name !== data.name) reject("Unexpected or overlapping node:test tests");
    stack.push(item);
    marks.enter(item);
  });
  stream.on("test:complete", data => {
    const cancelled = data.details.error?.failureType === "cancelledByParent";
    // After a failed before hook Node completes the children without a dequeue. Open them here.
    while (cancelled && stack.length < data.nesting + 2) {
      const child = stack.at(-1).children.shift();
      if (!child) break;
      stack.push(child);
      marks.enter(child);
    }
    const item = stack.pop();
    if (stack.length !== data.nesting + 1 || item.name !== data.name) {
      reject(`node:test ended "${data.name}" out of order. Its parent may have timed out or ended first.`);
    }
    // Node runs a test that a hook made but never reports it.
    if (item.children.length) reject(`node:test did not report "${item.children[0].name}". Create it outside hooks.`);
    const skipped = data.skip !== undefined || data.todo !== undefined;
    const failed = !skipped && !data.details.passed;
    if (failed) {
      reported.add(data.details.error);
      process.exitCode = 1;
      console.error(data.name, data.details.error);
    } else if (cancelled) reported.add(data.details.error);
    if (item.suite) marks.leave(item, failed && data.details.error?.failureType !== "subtestsFailed");
    else {
      marks.ids.set(item, item.id);
      if (!skipped || item.ran) marks.starts.set(item, marks.suites.get(item).time);
      marks.end(item, skipped ? "skipped" : failed ? "failed" : "passed");
    }
  });
  stream.on("end", () => {
    // Node also ends the tests when nothing is left that can settle a top level await.
    if (!loaded) reject(label + " never finished loading. Check its top level await.");
    if (invalid || stack.length !== 1 || root.children.length) throw invalid || Error("Incomplete node:test run");
    marks.leave(root, cleanupFailed);
    marks.write();
    complete = true;
  });
  stream.resume();
  // A file can await test() at the top level. Load it before Node defers execution until all files load.
  try {
    if (!marks.pick || selected.has(root.id)) await import(pathToFileURL(file));
    loaded = true;
    // The last hook of the file runs after its tests and other hooks.
    if (marks.pick) test.after(() => { release(); });
  } catch (error) {
    // Node ends here too. An open server or timer would keep this worker alive. Wait until the error is written.
    await new Promise(() => print(format(error) + "\n", () => exit(2)));
  }
} });
