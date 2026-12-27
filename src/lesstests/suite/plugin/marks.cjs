const fs = require("node:fs");
const path = require("node:path");
const { performance } = require("node:perf_hooks");

// A setup file can replace Date and process.hrtime before the reporter loads.
const ticks = performance.now.bind(performance);
const wall = require("node:vm").runInNewContext("Date.now");
let offset = measure();
let last = 0;

// Bracket a millisecond change. A pause between clock reads can spoil a sample.
function sample() {
  let left = ticks(), ms = wall();
  let best = 0.1, result;
  for (let i = 0, changes = 0; i < 100000 && changes < 3; i++) {
    const before = ticks(), next = wall();
    if (next !== ms) {
      const right = ticks();
      if (next === ms + 1 && right - left < best) {
        best = right - left;
        result = next - (left + right) / 2;
      }
      changes++;
    }
    left = before;
    ms = next;
  }
  return result;
}

// A busy machine can spoil every sample for a moment. Keep trying for about two seconds.
function measure() {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (attempt) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, Math.min(attempt, 20));
    const result = sample();
    if (result !== undefined) return result;
  }
}

function now() {
  // Bun's fake timers also stop performance.now. Without a proxy only the order counts, so step past equal times.
  if (process.env.LESSTESTS_RUNNER === "bun" && (process.env.LESSTESTS_EXCHANGES || process.env.LESSTESTS_FILE)) {
    last = Math.max(last + 1000, wall() * 1e6);
    return last;
  }
  if (offset === undefined) return 0;
  for (let attempt = 0; attempt < 2; attempt++) {
    if (attempt) offset = measure();
    if (offset === undefined) return 0;
    const before = wall(), ns = Math.round((ticks() + offset) * 1e6);
    if (ns >= before * 1e6 && ns < (wall() + 1) * 1e6) {
      if (ns < last - 100000) throw new Error("The system clock moved backwards. Retry the run.");
      last = Math.max(last, ns);
      return last;
    }
  }
  throw new Error("The system clock changed during measurement. Retry the run.");
}

// The WebSockets that this process opened, for the tests of the next write.
const opened = [];

// Only a proxy recording needs them. The in process recorder sees every WebSocket itself.
if (process.env.LESSTESTS_MARKS && !process.env.LESSTESTS_EXCHANGES) {
  const diagnostics = require("node:diagnostics_channel");
  // Without this function Node also has no such channel, and the tests run as before.
  const watch = (name, upgrade) => diagnostics.subscribe?.(name, ({ request }) => {
    if (!/^websocket$/i.test(upgrade(request))) return;
    // Through a proxy the path can be a full address. Keep a hash, since an address can hold a token.
    const target = request.path.replace(/^\w+:\/\/[^/?]*/, "").replace(/^(?!\/)/, "/");
    opened.push({ time: now(), hash: require("node:crypto").createHash("sha256").update(target).digest("hex") });
  });
  watch("http.client.request.start", request => request.getHeader("upgrade"));
  watch("undici:request:create", request => request.upgrade);
}

class Marks {
  ids = new Map();
  counts = new Map();
  starts = new Map();
  suites = new Map();
  rows = [];
  digests = new Map();
  sources = new Map();
  omitted = [];

  constructor(env = process.env) {
    if (process.env.LESSTESTS_URLS) {
      const urls = process.env.LESSTESTS_URLS.split(",");
      const variable = process.env.LESSTESTS_RUNNER === "jest" ? "JEST_WORKER_ID" : "VITEST_POOL_ID";
      const index = Number(process.env[variable]);
      if (!Number.isInteger(index) || index < 1 || !urls[index]) throw new Error("No proxy for this worker");
      env[process.env.LESSTESTS_URL_ENV] = urls[index];
      this.worker = "gw" + (index - 1);
    }
    if (process.env.LESSTESTS_EXCHANGES) this.stop = require("./in-process.cjs").start(now);
    if (process.env.LESSTESTS_FILE) {
      this.pick = new Set(fs.readFileSync(process.env.LESSTESTS_FILE, "utf8").split(/\r?\n/).filter(Boolean));
    }
  }

  select(test, file, titles) {
    const parts = [path.relative(process.cwd(), file), ...titles];
    const name = parts.map(encodeURIComponent).join("/");
    const count = (this.counts.get(name) || 0) + 1;
    this.counts.set(name, count);
    const id = process.env.LESSTESTS_RUNNER + "#" + name + "@" + count;
    if (this.pick && !this.pick.has(id)) return false;
    if (process.env.LESSTESTS_SOURCES === "1" || process.env.LESSTESTS_DAILY) {
      if (!this.digests.has(file)) {
        let digest = null;
        try {
          digest = require("node:crypto").createHash("sha256").update(fs.readFileSync(file)).digest("hex");
        } catch {
          // A virtual or unreadable file can never justify an omission.
        }
        this.digests.set(file, digest);
      }
      this.sources.set(id, this.digests.get(file));
    }
    this.ids.set(test, id);
    return true;
  }

  applyDaily(omit) {
    if (!process.env.LESSTESTS_DAILY) return;
    const { sources, dropped, unchanged } = JSON.parse(fs.readFileSync(process.env.LESSTESTS_DAILY, "utf8"));
    const file = id => id.split("/")[0];
    const own = new Set([...this.ids.values()].map(file));
    const others = new Set(unchanged.filter(name => !own.has(name)));
    const same = id => sources[id] && (this.sources.has(id) ? this.sources.get(id) === sources[id] : others.has(file(id)));
    for (const [test, id] of this.ids) {
      if (same(id) && dropped[id]?.every(same)) {
        omit(test);
        this.ids.delete(test);
        this.omitted.push({ test: id, outcome: "omitted" });
      }
    }
  }

  enter(suite) {
    this.suites.set(suite, { time: now(), index: this.rows.length });
  }

  start(test) {
    this.starts.set(test, now());
  }

  end(test, outcome) {
    const id = this.ids.get(test);
    if (!id) return;
    const end_ns = now();
    const start_ns = this.starts.get(test) ?? end_ns;
    this.rows.push({ test: id, start_ns, end_ns, outcome, worker: this.worker });
    this.starts.delete(test);
  }

  // Include shared setup and cleanup with the first and last tests that ran.
  leave(suite, failed) {
    const { time, index } = this.suites.get(suite);
    const rows = this.rows.slice(index);
    const first = rows.findIndex(row => row.start_ns !== row.end_ns);
    if (first < 0) return;
    const last = rows.findLastIndex(row => row.start_ns !== row.end_ns);
    for (const row of rows.slice(0, first)) row.start_ns = row.end_ns = time;
    rows[first].start_ns = time;
    const end = now();
    rows[last].end_ns = end;
    for (const row of rows.slice(last + 1)) row.start_ns = row.end_ns = end;
    if (failed) rows[last].outcome = "failed";
  }

  // Overlapping tests all get the WebSocket. One outside every test must not count for a neighbour.
  assign() {
    if (!this.rows.length) return;
    for (const { time, hash } of opened.splice(0)) {
      const tests = this.rows.filter(row => row.start_ns < row.end_ns && row.start_ns <= time && time <= row.end_ns);
      for (const row of tests) (row.websockets ??= []).push(hash);
      if (!tests.length) (this.rows[0].websockets_before ??= []).push(hash);
    }
  }

  write() {
    this.stop?.();
    this.assign();
    // Some runners never start the children of a skipped suite.
    const seen = new Set();
    for (const row of this.rows) {
      // A retried test cannot support a plan. During the daily run its file still needs a check.
      if (seen.has(row.test) && !process.env.LESSTESTS_DAILY) this.sources.delete(row.test);
      seen.add(row.test);
    }
    for (const [test, id] of this.ids) {
      if (!seen.has(id)) this.end(test, "skipped");
    }
    // Finish the tests, but refuse the recording if any boundary lacked a clock.
    if (offset === undefined && !this.pick && !process.env.LESSTESTS_DAILY) {
      const error = "Cannot align the worker clock with the proxy. Record again.";
      fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify({ error }) + "\n", { mode: 0o600 });
      return;
    }
    const lines = [...this.rows, ...this.omitted].map(row =>
      JSON.stringify({ ...row, project: this.project, source: this.sources.get(row.test) }) + "\n");
    fs.appendFileSync(process.env.LESSTESTS_MARKS, lines.join(""), { mode: 0o600 });
  }
}

module.exports = Marks;
