const fs = require("node:fs");
const path = require("node:path");

module.exports = class {
  rows = [];
  cleanups = [];

  onTestEnd(test, result) {
    // Reporter events can arrive late. Worker steps include shared hooks that
    // Playwright leaves out of the time charged to the test's timeout.
    const start = result.startTime.getTime();
    let end = start + result.duration;
    for (const step of result.steps) end = Math.max(end, step.startTime.getTime() + step.duration);
    const titles = [path.relative(process.cwd(), test.location.file), ...test.titlePath().slice(3)];
    const id = "playwright#" + titles.map(encodeURIComponent).join("/") + "@" + encodeURIComponent(test.id);
    const passed = result.status === "passed" && test.expectedStatus !== "failed";
    const outcome = result.status === "skipped" ? "skipped" : passed ? "passed" : "failed";
    // Start times have millisecond precision. Include the last partial millisecond,
    // bounded by the next worker start since the launcher uses one worker.
    const previous = this.rows.at(-1);
    if (previous) previous.end_ns = Math.min(previous.end_ns, start * 1e6);
    const row = { test: id, start_ns: start * 1e6, end_ns: (end + 1) * 1e6, outcome };
    this.rows.push(row);

    // Playwright may defer afterAll until the last skipped test in the file.
    if (outcome !== "skipped" || result.steps.some(step => step.title === "Before Hooks")) {
      this.last = { file: test.location.file, index: this.rows.length - 1 };
    } else if (this.last?.file === test.location.file && result.steps.some(step => step.title === "After Hooks")) {
      this.cleanups.push([this.last.index, this.rows.length - 1]);
    }
  }

  onEnd() {
    for (const [active, last] of this.cleanups) {
      const end = this.rows[last].end_ns;
      this.rows[active].end_ns = end;
      for (const skip of this.rows.slice(active + 1, last + 1)) skip.start_ns = skip.end_ns = end;
    }
    fs.writeFileSync(process.env.LESSTESTS_MARKS, this.rows.map(row => JSON.stringify(row) + "\n").join(""));
  }
};
