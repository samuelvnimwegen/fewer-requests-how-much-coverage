const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const local = require("node:module").createRequire(path.resolve("package.json"));

async function run(runner, args) {
  function launch(bin, flags, prefix = []) {
    const result = spawnSync(process.execPath, [local.resolve(bin), ...prefix, ...args, ...flags], { stdio: "inherit" });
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

function readDaily(file) {
  const text = fs.readFileSync(file, "utf8").replace(/\r\n?/g, "\n").trim();
  const invalid = new Error("Invalid daily plan. Make the plan again.");
  let plan;
  try { plan = JSON.parse(text); } catch { throw invalid; }
  const checksum = plan?.checksum;
  if (typeof checksum !== "string" ||
      require("node:crypto").createHash("sha256").update(text.replace(checksum, "")).digest("hex") !== checksum) {
    throw invalid;
  }
  const { version, recorded, sources, dropped } = plan;
  if (version !== 1 || !Number.isInteger(recorded) || !sources || !dropped ||
      typeof sources !== "object" || typeof dropped !== "object" ||
      Array.isArray(sources) || Array.isArray(dropped) ||
      Object.entries(dropped).some(([test, ids]) => !Object.hasOwn(sources, test) || !Array.isArray(ids) ||
        !ids.length || ids.some(id => typeof id !== "string" || id in dropped || !Object.hasOwn(sources, id)))) {
    throw invalid;
  }
  return plan;
}

function dailySummary(plan, marks) {
  const cases = new Map();
  for (const line of fs.readFileSync(marks, "utf8").split("\n").filter(Boolean)) {
    const row = JSON.parse(line);
    cases.set(row.test, row);
  }
  const rows = [...cases.values()];
  const ran = rows.filter(row => ["passed", "failed"].includes(row.outcome));
  const omitted = rows.filter(row => row.outcome === "omitted");
  const changed = rows.filter(row => !row.source || row.source !== plan.sources[row.test]);
  const hours = Math.max(0, Math.floor((Date.now() / 1000 - plan.recorded) / 3600));
  console.log(`lesstests: ${ran.length} ran, ${omitted.length} left out, ${changed.length} new or changed, ` +
    `recording ${Math.floor(hours / 24)}d ${hours % 24}h old`);
  if (!rows.length) throw new Error("No tests reported. Check the runner configuration.");
  if (omitted.some(row => plan.dropped[row.test].some(id => cases.get(id)?.outcome !== "passed"))) {
    throw new Error("A covering test did not pass. Run the full suite without --daily.");
  }
}

async function main() {
  const { positionals: [runner, ...args], values: { marks, file, daily, report: xml } } = parseArgs({
    allowPositionals: true, options: {
      marks: { type: "string" }, file: { type: "string" }, report: { type: "string" }, daily: { type: "string" },
    },
  });
  if ([marks, file, daily].filter(Boolean).length !== 1 || (xml && !file)) {
    throw new Error("Use --marks PATH, --daily PATH or --file PATH [--report PATH]");
  }
  if (daily && runner === "playwright") throw new Error("Playwright does not support --daily.");
  const plan = daily && readDaily(daily);
  process.env.LESSTESTS_DAILY = "";
  const temp = !marks && fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-"));
  try {
    const output = marks ? path.resolve(marks) : path.join(temp, "marks.jsonl");
    if (plan) {
      // Workers must use the exact plan we checked, even if the original file changes.
      process.env.LESSTESTS_DAILY = path.join(temp, "daily.json");
      fs.writeFileSync(process.env.LESSTESTS_DAILY, JSON.stringify(plan), { mode: 0o600 });
    }
    process.env.LESSTESTS_MARKS = output;
    process.env.LESSTESTS_FILE = file ? path.resolve(file) : "";
    process.env.LESSTESTS_RUNNER = runner;
    fs.writeFileSync(output, "");
    if (file && !fs.readFileSync(file, "utf8").trim()) return report(output, file, xml, 0);
    const status = await run(runner, args);
    if (file) report(output, file, xml, status);
    if (plan) dailySummary(plan, output);
    process.exitCode = status;
  } finally {
    if (temp) fs.rmSync(temp, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
