const { aroundEach, afterAll } = require("bun:test");
const Marks = require("./marks.cjs");
const marks = new Marks();
const seen = new Set();

if (!aroundEach) throw Error("Use Bun 1.5 or newer.");
aroundEach(async (run, taskContext) => {
  const { task } = taskContext;
  const { id, name, file, result } = task;
  if (task.repeats || marks.starts.size || !id || file.filepath !== process.env.LESSTESTS_SOURCE) {
    throw Error("Use one serial Bun test file without repeats.");
  }
  if (!result.retryCount) {
    if (seen.has(id)) throw Error("Repeated Bun task id");
    seen.add(id);
    const titles = [name];
    for (let group = task.suite; group; group = group.suite) titles.unshift(group.name);
    if (!marks.select(id, file.filepath, titles)) return taskContext.skip();
  }
  if (!marks.ids.has(id)) throw Error("Unexpected Bun retry");
  marks.start(id);
  await run();
  const outcome = { pass: "passed", fail: "failed", skip: "skipped" }[task.result.state];
  if (!outcome) throw Error("Unknown Bun test result");
  marks.end(id, outcome);
});

afterAll(() => marks.write());
