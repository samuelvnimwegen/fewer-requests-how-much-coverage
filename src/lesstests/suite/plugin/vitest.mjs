import * as vitest from "vitest";
import Marks from "./marks.cjs";

const legacy = "vitest/runners";
const TestRunner = vitest.TestRunner ?? (await import(legacy)).VitestTestRunner;

export default class extends TestRunner {
  onCollected(files) {
    this.marks = new Marks();
    for (const file of files) this.collect(file, file.projectName ? [file.projectName] : []);
    this.marks.applyDaily(test => { test.mode = "skip"; });
  }

  collect(suite, titles) {
    let selected = false;
    for (const task of suite.tasks) {
      const names = [...titles, task.name];
      const keep = task.type === "suite" ? this.collect(task, names)
        : this.marks.select(task, task.file.filepath, names);
      if (!keep) task.mode = "skip";
      else selected = true;
    }
    if (!selected) suite.mode = "skip";
    return selected;
  }

  // A runtime skip returns from Vitest without calling onAfterRunTask.
  finishSkipped() {
    for (const test of this.marks.starts.keys()) {
      if (test.result?.state === "skip") this.marks.end(test, "skipped");
    }
  }

  async onBeforeRunSuite(suite) {
    this.finishSkipped();
    await super.onBeforeRunSuite(suite);
    this.marks.enter(suite);
  }

  async onBeforeRunTask(test) {
    this.finishSkipped();
    await super.onBeforeRunTask(test);
    if (test.mode === "run" || test.mode === "queued") this.marks.start(test);
    else this.marks.end(test, "skipped");
  }

  onBeforeTryTask(test, attempt) {
    if (attempt.retry) {
      this.marks.end(test, "failed");
      this.marks.start(test);
    }
    return super.onBeforeTryTask(test, attempt);
  }

  onAfterRunTask(test) {
    super.onAfterRunTask(test);
    const state = test.result.state;
    this.marks.end(test, state === "pass" ? "passed" : state === "fail" ? "failed" : "skipped");
  }

  async onAfterRunSuite(suite) {
    this.finishSkipped();
    await super.onAfterRunSuite(suite);
    this.marks.leave(suite, suite.result.errors?.length);
  }

  onAfterRunFiles() {
    super.onAfterRunFiles();
    this.marks.write();
  }
}
