const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const local = require("node:module").createRequire(path.resolve("package.json"));

async function run(runner, args) {
  function launch(bin, flags) {
    const result = spawnSync(process.execPath, [local.resolve(bin), ...args, ...flags], { stdio: "inherit" });
    if (result.error) throw result.error;
    return result.status ?? 1;
  }
  switch (runner) {
    case "jest":
      return launch("jest/bin/jest", ["--runInBand", "--maxConcurrency=1", "--no-cache",
        "--env=" + require.resolve("./jest.cjs")]);
    case "vitest": {
      const { parseCLI, startVitest } = await import(local.resolve("vitest/node"));
      const { filter, options } = parseCLI(["vitest", "run", ...args]);
      const ctx = await startVitest("test", filter, {
        ...options, watch: false, fileParallelism: false, maxConcurrency: 1, cache: false,
        runner: require.resolve("./vitest.mjs"),
      });
      await ctx.close();
      if (ctx.state?.getUnhandledErrors?.().length || ctx.state?.getFiles?.().some(f => f.result?.errors?.length)) {
        throw new Error("Vitest failed outside a test. Check its output and record again.");
      }
      return process.exitCode || 0;
    }
    default: throw new Error("Unknown runner " + runner);
  }
}

function results(marks, status) {
  const cases = new Map();
  for (const line of fs.readFileSync(marks, "utf8").split("\n").filter(Boolean)) {
    const { test, outcome, error } = JSON.parse(line);
    if (error) throw new Error(error);
    cases.set(test, outcome);
  }
  // An error outside a test must never give repair a green report.
  if (status && ![...cases.values()].includes("failed")) throw new Error("The runner failed outside a test.");
  return cases;
}

function report(marks, file, xml, status) {
  const cases = results(marks, status);
  const picked = fs.readFileSync(file, "utf8").split(/\r?\n/).filter(Boolean);
  if (picked.length !== cases.size || picked.some(test => !cases.has(test))) {
    throw new Error("The runner did not report exactly the picked tests. Check the suite and runner options.");
  }
  if (!xml) return;
  const rows = [...cases].map(([test, outcome]) => {
    const [runner, name] = test.split("#");
    const result = outcome === "passed" ? "" : outcome === "failed" ? "<failure/>" : "<skipped/>";
    return `<testcase classname="${runner}" name="${name}">${result}</testcase>`;
  });
  fs.writeFileSync(xml, "<testsuite>\n" + rows.join("\n") + "\n</testsuite>\n");
}

async function main() {
  const { positionals: [runner, ...args], values: { marks, file, report: xml } } = parseArgs({
    allowPositionals: true, options: { marks: { type: "string" }, file: { type: "string" }, report: { type: "string" } },
  });
  if (!!marks === !!file || (xml && !file)) throw new Error("Use --marks PATH or --file PATH [--report PATH]");
  const temp = file && fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-"));
  try {
    const output = marks ? path.resolve(marks) : path.join(temp, "marks.jsonl");
    process.env.LESSTESTS_MARKS = output;
    process.env.LESSTESTS_FILE = file ? path.resolve(file) : "";
    process.env.LESSTESTS_RUNNER = runner;
    fs.writeFileSync(output, "");
    if (file && !fs.readFileSync(file, "utf8").trim()) return report(output, file, xml, 0);
    try {
      const status = await run(runner, args);
      if (file) report(output, file, xml, status);
      else results(output, status);
      process.exitCode = status;
    } catch (error) {
      if (marks) fs.writeFileSync(output, "Incomplete recording. Record again.\n");
      throw error;
    }
  } finally {
    if (temp) fs.rmSync(temp, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
