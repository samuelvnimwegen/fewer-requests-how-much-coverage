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

function measure() {
  for (let attempt = 0; attempt < 5; attempt++) {
    if (attempt) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 1);
    const result = sample();
    if (result !== undefined) return result;
  }
}

function now() {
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

class Marks {
  ids = new Map();
  counts = new Map();
  starts = new Map();
  suites = new Map();
  rows = [];

  constructor() {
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
    this.ids.set(test, id);
    return true;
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
    this.rows.push({ test: id, start_ns, end_ns, outcome });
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

  write() {
    // Some runners never start the children of a skipped suite.
    const seen = new Set(this.rows.map(row => row.test));
    for (const [test, id] of this.ids) {
      if (!seen.has(id)) this.end(test, "skipped");
    }
    // Finish the tests, but refuse the recording if any boundary lacked a clock.
    if (offset === undefined && !this.pick) {
      const error = "Cannot align the worker clock with the proxy. Record again.";
      fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify({ error }) + "\n");
      return;
    }
    fs.appendFileSync(process.env.LESSTESTS_MARKS, this.rows.map(row => JSON.stringify(row) + "\n").join(""));
  }
}

module.exports = Marks;
