const fs = require("node:fs");
const path = require("node:path");
const { performance } = require("node:perf_hooks");

// Read the worker clock, even when the suite replaces Date with a fake.
function now() {
  return Math.round((performance.timeOrigin + performance.now()) * 1e6);
}

class Marks {
  ids = new Map();
  counts = new Map();
  starts = new Map();
  suites = new Map();
  rows = [];

  constructor(env = process.env) {
    if (process.env.LESSTESTS_URLS) {
      const urls = process.env.LESSTESTS_URLS.split(",");
      const variable = process.env.LESSTESTS_RUNNER === "jest" ? "JEST_WORKER_ID" : "VITEST_POOL_ID";
      const index = Number(process.env[variable]);
      if (!Number.isInteger(index) || index < 1 || !urls[index]) throw new Error("No proxy for this worker");
      env[process.env.LESSTESTS_URL_ENV] = urls[index];
      this.worker = "gw" + (index - 1);
    }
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

  write() {
    // Some runners never start the children of a skipped suite.
    const seen = new Set(this.rows.map(row => row.test));
    for (const [test, id] of this.ids) {
      if (!seen.has(id)) this.end(test, "skipped");
    }
    fs.appendFileSync(process.env.LESSTESTS_MARKS, this.rows.map(row => JSON.stringify(row) + "\n").join(""));
  }
}

module.exports = Marks;
