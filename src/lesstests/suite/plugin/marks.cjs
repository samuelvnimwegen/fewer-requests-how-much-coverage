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
    const { sources, dropped } = JSON.parse(fs.readFileSync(process.env.LESSTESTS_DAILY, "utf8"));
    const same = id => this.sources.get(id) && this.sources.get(id) === sources[id];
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

  write() {
    this.stop?.();
    // Some runners never start the children of a skipped suite.
    const seen = new Set(this.rows.map(row => row.test));
    for (const [test, id] of this.ids) {
      if (!seen.has(id)) this.end(test, "skipped");
    }
    const lines = [...this.rows, ...this.omitted].map(row =>
      JSON.stringify({ ...row, source: this.sources.get(row.test) }) + "\n");
    fs.appendFileSync(process.env.LESSTESTS_MARKS, lines.join(""));
  }
}

module.exports = Marks;
