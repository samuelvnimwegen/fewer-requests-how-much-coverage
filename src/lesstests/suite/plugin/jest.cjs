const Marks = require("./marks.cjs");
const node = require(require.resolve("jest-environment-node", { paths: [process.cwd()] }));

// Jest 27 exports the class itself.
module.exports = class extends (node.TestEnvironment ?? node) {
  marks = new Marks(this.global?.process.env);
  failed = new Set();

  constructor(config, context) {
    super(config, context);
    this.file = context.testPath;
  }

  collect(suite, titles) {
    for (const child of suite.children) {
      const names = [...titles, child.name];
      if (child.type === "describeBlock") this.collect(child, names);
      else if (!this.marks.select(child, this.file, names)) child.mode = "skip";
    }
  }

  handleTestEvent({ name, test, describeBlock, hook }, state) {
    switch (name) {
      case "run_start":
        this.collect(state.rootDescribeBlock, []);
        this.marks.applyDaily(test => { test.mode = "skip"; });
        break;
      case "run_describe_start": this.marks.enter(describeBlock); break;
      // Before Jest 29.6 only test_start exists. It also comes before a skip, which must not get a window.
      case "test_start":
      case "test_started": this.marks.start(test); break;
      case "test_skip":
      case "test_todo":
        this.marks.starts.delete(test);
        this.marks.end(test, "skipped");
        break;
      case "test_done": this.marks.end(test, test.errors.length ? "failed" : "passed"); break;
      case "hook_failure":
        if (hook.type === "afterAll") this.failed.add(hook.parent);
        break;
      case "run_describe_finish": this.marks.leave(describeBlock, this.failed.has(describeBlock)); break;
      case "run_finish": this.marks.write(); break;
    }
  }
};
