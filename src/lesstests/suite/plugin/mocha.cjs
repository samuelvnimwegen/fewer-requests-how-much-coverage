const Marks = require("./marks.cjs");

// Mocha loads test modules before it constructs the reporter.
let preloaded = process.env.LESSTESTS_EXCHANGES ? new Marks() : null;

module.exports = class {
  constructor(runner) {
    const marks = preloaded || new Marks();
    preloaded = null;
    const failed = new Set();
    // A done() inside a request handler starts the next hook or test in that handler's async context.
    function clear(runnable) {
      const { run } = Object.getPrototypeOf(runnable);
      runnable.run = function (done) {
        return require("./in-process.cjs").outside(() => run.call(this, done));
      };
    }
    if (process.env.LESSTESTS_EXCHANGES) for (const event of ["hook", "test"]) runner.on(event, clear);
    function collect(suite) {
      suite.tests = suite.tests.filter(test => marks.select(test, test.file, test.titlePath()));
      for (const child of suite.suites) collect(child);
    }
    // Mocha emits test end before afterEach. Close the window at the next boundary.
    let active;
    let outcome;
    function finish() {
      if (active) marks.end(active, outcome);
      active = undefined;
    }
    let expected, bailed = false, finished = 0;
    runner.on("test end", () => { finished++; });
    runner.on("start", () => {
      collect(runner.suite);
      const omitted = new Set();
      marks.applyDaily(test => omitted.add(test));
      function filter(suite) {
        suite.tests = suite.tests.filter(test => !omitted.has(test));
        for (const child of suite.suites) filter(child);
      }
      if (omitted.size) filter(runner.suite);
      expected = runner.grepTotal?.(runner.suite);
    });
    runner.on("suite", suite => {
      finish();
      marks.enter(suite);
    });
    runner.on("test", test => {
      finish();
      active = test.retriedTest() || test;
      outcome = "failed";
      marks.start(active);
    });
    runner.on("pass", () => { outcome = "passed"; });
    runner.on("pending", test => {
      if (active === (test.retriedTest() || test)) outcome = "skipped";
      else {
        finish();
        marks.end(test, "skipped");
      }
    });
    runner.on("fail", (test, error) => {
      outcome = "failed";
      if (test.parent?.bail?.()) bailed = true;
      if (!active && test.type === "hook") failed.add(test.parent);
      console.error(test.fullTitle(), error);
    });
    runner.on("suite end", suite => {
      finish();
      marks.leave(suite, failed.has(suite));
    });
    runner.on("end", () => {
      if ((bailed || runner._abort) && finished < expected) {
        const error = "Mocha stopped early. Record again without bail.";
        require("node:fs").appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify({ error }) + "\n");
      } else marks.write();
    });
  }
};
