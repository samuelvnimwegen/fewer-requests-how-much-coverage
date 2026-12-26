const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const local = require("node:module").createRequire(path.resolve("package.json"));

async function run(runner, args, workers) {
  function launch(bin, flags, prefix = []) {
    const result = spawnSync(process.execPath, [local.resolve(bin), ...prefix, ...args, ...flags], { stdio: "inherit" });
    if (result.error) throw result.error;
    return result.status ?? 1;
  }
  switch (runner) {
    case "jest":
      return launch("jest/bin/jest", [
        workers ? "--maxWorkers=" + workers : "--runInBand",
        "--maxConcurrency=1", "--no-cache", "--env=" + require.resolve("./jest.cjs"),
      ]);
    case "vitest": {
      const { parseCLI, startVitest } = await import(local.resolve("vitest/node"));
      const { filter, options } = parseCLI(["vitest", "run", ...args]);
      const ctx = await startVitest("test", filter, {
        ...options, watch: false, fileParallelism: !!workers, maxConcurrency: 1, cache: false,
        ...(workers && { maxWorkers: workers }),
        runner: require.resolve("./vitest.mjs"),
      });
      await ctx.close();
      return process.exitCode || 0;
    }
    case "mocha":
      return launch("mocha/bin/mocha.js", ["--no-parallel", "--reporter", require.resolve("./mocha.cjs")]);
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

async function main() {
  const { positionals: [runner, ...args], values: { marks, file, report: xml, urls, "url-env": variable } } = parseArgs({
    allowPositionals: true, options: {
      marks: { type: "string" }, file: { type: "string" }, report: { type: "string" },
      urls: { type: "string" }, "url-env": { type: "string", default: "API_URL" },
    },
  });
  if (!!marks === !!file || (xml && !file)) throw new Error("Use --marks PATH or --file PATH [--report PATH]");
  const proxies = urls ? urls.split(",") : [];
  if (urls && (!marks || proxies.length < 2 || new Set(proxies).size !== proxies.length || proxies.includes(""))) {
    throw new Error("Use the distinct proxy URLs printed by watch with --marks.");
  }
  process.env.LESSTESTS_URLS = urls || "";
  process.env.LESSTESTS_URL_ENV = variable;
  if (urls) process.env[variable] = proxies[0];
  const temp = file && fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-"));
  try {
    const output = marks ? path.resolve(marks) : path.join(temp, "marks.jsonl");
    process.env.LESSTESTS_MARKS = output;
    process.env.LESSTESTS_FILE = file ? path.resolve(file) : "";
    process.env.LESSTESTS_RUNNER = runner;
    fs.writeFileSync(output, "");
    if (file && !fs.readFileSync(file, "utf8").trim()) return report(output, file, xml, 0);
    const status = await run(runner, args, urls ? proxies.length - 1 : 0);
    if (file) report(output, file, xml, status);
    process.exitCode = status;
  } finally {
    if (temp) fs.rmSync(temp, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
