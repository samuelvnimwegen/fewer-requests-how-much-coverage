const Marks = require("./marks.cjs");
const connections = require("./connections.cjs");
const node = require(require.resolve("jest-environment-node", { paths: [process.cwd()] }));

connections.guard();

// Jest 27 exports the class itself.
module.exports = class extends (node.TestEnvironment ?? node) {
  marks = new Marks(this.global?.process.env);
  failed = new Set();
  bodies = new Map();

  constructor(config, context) {
    super(config, context);
    this.file = context.testPath;
    // Two projects can run one file with the same titles, which looks like a retry in the marks.
    if (config.globalConfig?.projects.length > 1) this.marks.project = config.projectConfig.id;
  }

  async setup() {
    connections.hold();
    await super.setup();
  }

  async teardown() {
    await super.teardown();
    connections.release();
  }

  collect(suite, titles) {
    for (const child of suite.children) {
      const names = [...titles, child.name];
      if (child.type === "describeBlock") this.collect(child, names);
      else if (!this.marks.select(child, this.file, names)) child.mode = "skip";
      else if (child.concurrent) {
        // Jest 29 calls every concurrent body before the first test starts. Give it an empty one until then.
        this.bodies.set(child, child.fn);
        child.fn = async () => {};
      }
    }
  }

  handleTestEvent({ name, test, describeBlock, hook, runtimeGlobals }, state) {
    switch (name) {
      case "setup":
        // Jest 27 calls a concurrent body while it loads the file. Make it a plain test there.
        if (!node.TestEnvironment) {
          const { test } = runtimeGlobals;
          const only = Object.assign(test.only.bind(null), test.concurrent.only);
          test.concurrent = Object.assign(test.bind(null), test.concurrent, { only });
        }
        break;
      case "run_start":
        this.collect(state.rootDescribeBlock, []);
        this.marks.applyDaily(test => { test.mode = "skip"; });
        break;
      case "run_describe_start": this.marks.enter(describeBlock); break;
      // Before Jest 29.6 only test_start exists. It also comes before a skip, which must not get a window.
      case "test_start":
        if (this.bodies.has(test)) test.fn = this.bodies.get(test);
        this.marks.start(test);
        break;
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
