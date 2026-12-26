const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const local = require("node:module").createRequire(path.resolve("package.json"));

function checkFiles(files) {
  const lines = fs.readFileSync(process.env.LESSTESTS_MARKS, "utf8").split("\n").filter(Boolean);
  const starts = new Set(lines.map(line => JSON.parse(line)).filter(row => row.start_ns != null)
    .map(row => row.test.split("#")[1].split("/")[0]));
  for (const file of files) {
    const id = encodeURIComponent(path.relative(process.cwd(), file));
    if (!starts.has(id)) throw Error("No test marks for " + file + ". Check the runner setup and environment overrides.");
  }
}

async function run(runner, args) {
  function launch(bin, flags, prefix = []) {
    const result = spawnSync(process.execPath, [local.resolve(bin), ...prefix, ...args, ...flags], { stdio: "inherit" });
    if (result.error) throw result.error;
    if (result.signal) throw new Error("Runner interrupted by " + result.signal);
    return result.status ?? 1;
  }
  switch (runner) {
    case "jest": {
      const flags = ["--runInBand", "--maxConcurrency=1", "--no-cache", "--env=" + require.resolve("./jest.cjs")];
      if (process.env.LESSTESTS_FILE) return launch("jest/bin/jest", flags);
      if (args.some(arg => /^--output-?file(=|$)/i.test(arg))) {
        throw Error("Remove --outputFile because lesstests needs the Jest JSON report to check every test file.");
      }
      const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-jest-"));
      try {
        const output = path.join(dir, "results.json");
        const status = launch("jest/bin/jest", [...flags, "--json", "--outputFile=" + output]);
        checkFiles(JSON.parse(fs.readFileSync(output, "utf8")).testResults.map(result => result.name));
        return status;
      } finally {
        fs.rmSync(dir, { recursive: true, force: true });
      }
    }
    case "vitest": {
      const { parseCLI, createVitest } = await import(local.resolve("vitest/node"));
      const { filter, options } = parseCLI(["vitest", "run", ...args]);
      process.env.TEST = process.env.VITEST = "true";
      process.env.NODE_ENV ??= "test";
      const ctx = await createVitest("test", {
        ...options, watch: false, fileParallelism: false, maxConcurrency: 1, cache: false,
      });
      try {
        // Inline projects and workspace files can discard root runner options.
        for (const { config } of ctx.projects) {
          if (config.browser?.enabled || config.typecheck?.enabled) {
            throw Error("Select only Node test projects. Vitest browser and typecheck projects are unsupported.");
          }
          config.runner = require.resolve("./vitest.mjs");
          config.maxConcurrency = 1;
        }
        await ctx.start(filter);
        if (!process.env.LESSTESTS_FILE) checkFiles(ctx.state.getFiles().map(file => file.filepath));
      } finally { await ctx.close(); }
      return process.exitCode || 0;
    }
    case "mocha":
      return launch("mocha/bin/mocha.js", ["--no-parallel", "--reporter", require.resolve("./mocha.cjs")],
        process.env.LESSTESTS_EXCHANGES ? ["--require", require.resolve("./in-process.cjs")] : []);
    case "playwright": {
      const flags = ["--workers=1", "--reporter=line," + require.resolve("./playwright.cjs")];
      if (process.env.LESSTESTS_FILE) {
        // Use the runner's own ids, so even newlines or grep characters are literal.
        const list = path.join(path.dirname(process.env.LESSTESTS_MARKS), "selected.json");
        const picked = fs.readFileSync(process.env.LESSTESTS_FILE, "utf8").split(/\r?\n/).filter(Boolean);
        const failedTests = picked.map(id => decodeURIComponent(id.slice(id.lastIndexOf("@") + 1)));
        fs.writeFileSync(list, JSON.stringify({ status: "failed", failedTests }));
        flags.push("--last-failed", "--last-failed-file", list);
      }
      return launch("@playwright/test/cli", flags, ["test"]);
    }
    default: throw new Error("Unknown runner " + runner);
  }
}

function report(marks, file, xml, status) {
  const cases = new Map();
  for (const line of fs.readFileSync(marks, "utf8").split("\n").filter(Boolean)) {
    const { test, outcome } = JSON.parse(line);
    cases.set(test, outcome);
  }
  const picked = fs.readFileSync(file, "utf8").split(/\r?\n/).filter(Boolean);
  if (picked.length !== cases.size || picked.some(test => !cases.has(test))) {
    throw new Error("The runner did not report exactly the picked tests. Check the suite and runner options.");
  }
  // An error outside a test must never give repair a green report.
  if (status && ![...cases.values()].includes("failed")) throw new Error("The runner failed outside a test.");
  if (!xml) return;
  const rows = [...cases].map(([test, outcome]) => {
    const [runner, name] = test.split("#");
    const result = outcome === "passed" ? "" : outcome === "failed" ? "<failure/>" : "<skipped/>";
    return `<testcase classname="${runner}" name="${name}">${result}</testcase>`;
  });
  fs.writeFileSync(xml, "<testsuite>\n" + rows.join("\n") + "\n</testsuite>\n");
}

function begin(log, fresh) {
  if (fresh && fs.existsSync(log)) throw new Error("Use a fresh recording folder.");
  const flag = fresh ? "wx" : "w";
  fs.writeFileSync(log + ".status", "started\n", { flag });
  fs.writeFileSync(log, "", { flag });
}

async function finish(log) {
  let count = 0;
  const hash = require("node:crypto").createHash("sha256");
  for await (const chunk of fs.createReadStream(log)) {
    hash.update(chunk);
    for (let i = chunk.indexOf(10); i !== -1; i = chunk.indexOf(10, i + 1)) count++;
  }
  fs.appendFileSync(log + ".status", "complete " + count + " " + hash.digest("hex") + "\n");
}

async function main() {
  const { positionals: [runner, ...args], values: { marks, file, report: xml, "in-process": direct } } = parseArgs({
    allowPositionals: true,
    options: {
      "in-process": { type: "string" }, marks: { type: "string" },
      file: { type: "string" }, report: { type: "string" },
    },
  });
  if ([marks, file, direct].filter(Boolean).length !== 1 || (xml && !file)) {
    throw new Error("Use --in-process DIR, --marks PATH or --file PATH [--report PATH]");
  }
  process.env.LESSTESTS_EXCHANGES = "";
  if (direct) {
    if (!["mocha", "jest", "vitest"].includes(runner)) throw new Error("Use mocha, jest or vitest in process");
    fs.mkdirSync(direct, { recursive: true });
    const log = path.resolve(direct, "exchanges.jsonl");
    begin(log, true);
    process.env.LESSTESTS_EXCHANGES = log;
  }
  const temp = file && fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-"));
  try {
    const output = marks ? path.resolve(marks) : path.resolve(direct || temp, "marks.jsonl");
    process.env.LESSTESTS_MARKS = output;
    process.env.LESSTESTS_FILE = file ? path.resolve(file) : "";
    process.env.LESSTESTS_RUNNER = runner;
    if (file) fs.writeFileSync(output, "");
    else begin(output, !!direct);
    if (file && !fs.readFileSync(file, "utf8").trim()) return report(output, file, xml, 0);
    const status = await run(runner, args);
    if (file) report(output, file, xml, status);
    else {
      if (status && !fs.readFileSync(output, "utf8").split("\n").some(line => line && JSON.parse(line).outcome === "failed")) {
        throw new Error("The runner failed outside a test. Record again after checking its output.");
      }
      if (!fs.statSync(output).size) throw Error("No test marks. Check the runner setup and test paths.");
      if (direct) await finish(process.env.LESSTESTS_EXCHANGES);
      await finish(output);
    }
    process.exitCode = status;
  } finally {
    if (temp) fs.rmSync(temp, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
