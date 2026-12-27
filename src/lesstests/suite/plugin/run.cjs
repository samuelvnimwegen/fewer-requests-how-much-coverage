const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { parseArgs } = require("node:util");
const local = require("node:module").createRequire(path.resolve("package.json"));

function checkFiles(files) {
  const lines = fs.readFileSync(process.env.LESSTESTS_MARKS, "utf8").split("\n").filter(Boolean);
  const starts = new Set();
  for (const line of lines) {
    const row = JSON.parse(line);
    if (row.error) throw new Error(row.error);

    // A daily run can leave out every test of a file. Its worker still writes a row for each of them.
    if (row.start_ns != null || row.outcome === "omitted") starts.add(row.test.split("#")[1].split("/")[0]);
  }
  for (const file of files) {
    const id = encodeURIComponent(path.relative(process.cwd(), file));
    if (!starts.has(id)) throw Error("No test marks for " + file + ". Check the runner setup and environment overrides.");
  }
}

function distinct(args, kind = "test") {
  const files = args.map(file => fs.realpathSync(file));
  if (!files.length || new Set(files).size !== files.length || files.some(file => !fs.statSync(file).isFile())) {
    throw Error("Pass distinct " + kind + " files after --");
  }
  return files;
}

function writePrivate(path, text, flag = "w") {
  const fd = fs.openSync(path, flag, 0o600);
  try {
    if (process.platform !== "win32" && fs.fstatSync(fd).isFile()) fs.fchmodSync(fd, 0o600);
    fs.writeFileSync(fd, text);
  } finally {
    fs.closeSync(fd);
  }
}

// A worker sees only its own test file. Tell it which files of the covering tests also run and did not change.
function shareFiles(files) {
  const plan = JSON.parse(fs.readFileSync(process.env.LESSTESTS_DAILY, "utf8"));
  const running = new Set(files.map(file => encodeURIComponent(path.relative(process.cwd(), file))));
  const covering = new Map(Object.values(plan.dropped).flat().map(id => [id.split("/")[0], plan.sources[id]]));
  plan.unchanged = [...covering].filter(([name, source]) => {
    const file = name.slice(name.indexOf("#") + 1);
    if (!source || !running.has(file)) return false;
    try {
      const text = fs.readFileSync(decodeURIComponent(file));
      return require("node:crypto").createHash("sha256").update(text).digest("hex") === source;
    } catch {
      return false;
    }
  }).map(([name]) => name);
  writePrivate(process.env.LESSTESTS_DAILY, JSON.stringify(plan));
}

function listJest(args) {
  const command = [local.resolve("jest/bin/jest"), ...args, "--listTests", "--json"];
  const { stdout } = spawnSync(process.execPath, command, { encoding: "utf8", maxBuffer: 2 ** 28 });
  try { return JSON.parse(stdout.trim().split("\n").at(-1)); } catch { return []; }
}

async function run(runner, args, workers) {
  function launch(bin, flags, prefix = []) {
    const result = spawnSync(process.execPath, [local.resolve(bin), ...prefix, ...args, ...flags], { stdio: "inherit" });
    if (result.error) throw result.error;
    if (result.signal) throw new Error("Runner interrupted by " + result.signal);
    return result.status ?? 1;
  }

  switch (runner) {
    case "bun": return require("./bun-run.cjs").run(args, results);
    case "deno": return require("./deno-run.cjs").run(args);
    case "node": {
      let status = 0;
      for (const file of args) {
        // A loader for TypeScript, such as --import tsx, is an option of this process.
        const child = spawnSync(process.execPath, [...process.execArgv, require.resolve("./node-test.cjs"), file], { stdio: "inherit" });
        if (child.error) throw child.error;
        if (child.status === null || child.status > 1) throw Error("Node test worker failed");
        status ||= child.status;
      }
      return status;
    }
    case "jest": {
      const flags = [workers ? "--maxWorkers=" + workers : "--runInBand", "--maxConcurrency=1", "--no-cache", "--env=" + require.resolve("./jest.cjs")];

      // A minimum for the whole suite says nothing about a part of it.
      if (!args.some(arg => /^--coverage-?threshold(=|$)/i.test(arg))) flags.push("--coverageThreshold={}");
      if (process.env.LESSTESTS_FILE) {
        return launch("jest/bin/jest", [...flags, ...await require("./picked-files.cjs").jestFlags(args, local)]);
      }
      if (process.env.LESSTESTS_DAILY) shareFiles(listJest(args));
      const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-jest-"));
      try {
        const output = path.join(dir, "results.json");
        const status = launch("jest/bin/jest", [...flags, "--json", "--outputFile=" + output]);
        if (!fs.existsSync(output)) throw Error("No Jest report. Check the log. Run Jest again without bail.");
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
        ...options, watch: false, fileParallelism: !!workers, maxConcurrency: 1, cache: false,
        ...(workers && { maxWorkers: workers }),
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

        // A minimum for the whole suite says nothing about a part of it.
        if (ctx.config?.coverage && !options.coverage?.thresholds) delete ctx.config.coverage.thresholds;

        // Vitest splits shards after this list. In a shard each file keeps to itself.
        if (process.env.LESSTESTS_DAILY && !ctx.config?.shard) {
          const files = await ctx.getRelevantTestSpecifications?.(filter).catch(() => []);
          shareFiles((files || []).map(file => file.moduleId));
        }
        const own = process.env.LESSTESTS_FILE && await require("./picked-files.cjs").vitestFilter(ctx, filter);
        await ctx.start(own || filter);
        if (ctx.isCancelling) throw Error("Vitest stopped early. Record again without bail.");
        if (ctx.state?.getUnhandledErrors?.().length || ctx.state?.getFiles?.().some(f => f.result?.errors?.length)) {
          throw new Error("Vitest failed outside a test. Check its output and record again.");
        }
        if (!process.env.LESSTESTS_FILE) checkFiles(ctx.state.getFiles().map(file => file.filepath));
      } finally { await ctx.close(); }
      return process.exitCode || 0;
    }
    case "mocha":
      // Mocha up to 9 has bin/mocha and later versions have bin/mocha.js. Node finds both this way.
      return launch("mocha/bin/mocha", ["--no-parallel", "--reporter", require.resolve("./mocha.cjs")],
        process.env.LESSTESTS_EXCHANGES ? ["--require", require.resolve("./mocha.cjs")] : []);
    case "playwright": {
      const flags = ["--workers=1", "--reporter=line," + require.resolve("./playwright.cjs")];
      if (process.env.LESSTESTS_FILE) {
        // Use the runner's own ids, so even newlines or grep characters are literal.
        const list = path.join(path.dirname(process.env.LESSTESTS_MARKS), "selected.json");
        const picked = fs.readFileSync(process.env.LESSTESTS_FILE, "utf8").split(/\r?\n/).filter(Boolean);
        const failedTests = picked.map(id => decodeURIComponent(id.slice(id.lastIndexOf("@") + 1)));
        writePrivate(list, JSON.stringify({ status: "failed", failedTests }));
        flags.push("--last-failed", "--last-failed-file", list);
      }
      return launch("@playwright/test/cli", flags, ["test"]);
    }
  }
}

function results(marks) {
  const cases = new Map();
  for (const line of fs.readFileSync(marks, "utf8").split("\n").filter(Boolean)) {
    const row = JSON.parse(line);
    if (row.error) throw new Error(row.error);
    if (cases.has(row.test) && cases.get(row.test).project !== row.project) {
      const file = decodeURIComponent(row.test.split("#")[1].split("/")[0]);
      throw Error(`Jest ran ${file} in more than one project. Choose one with --selectProjects or --projects after --.`);
    }
    const before = cases.get(row.test);
    row.retried = !!before && (before.retried || before.outcome === "failed");
    cases.set(row.test, row);
  }
  return cases;
}

// A listed test without a result can have ended the runner, perhaps because an earlier test is missing.
function unfinished(marks, file) {
  let rows;
  try { rows = fs.readFileSync(marks, "utf8").split("\n").filter(Boolean).map(line => JSON.parse(line)); } catch { return true; }
  const done = new Set(rows.filter(row => row.outcome).map(row => row.test));
  return !rows.some(row => row.error) && fs.readFileSync(file, "utf8").split(/\r?\n/).some(test => test && !done.has(test));
}

function report(cases, file, xml) {
  const picked = fs.readFileSync(file, "utf8").split(/\r?\n/).filter(Boolean);
  if (picked.length !== cases.size || picked.some(test => !cases.has(test))) {
    throw new Error("The runner did not report exactly the picked tests. Check the suite and runner options.");
  }
  if (!xml) return;
  const rows = [...cases].map(([test, { outcome, retried }]) => {
    const [runner, name] = test.split("#");
    const result = outcome === "passed" ? (retried ? "<flakyFailure/>" : "") : outcome === "failed" ? "<failure/>" : "<skipped/>";
    return `<testcase classname="${runner}" name="${name}">${result}</testcase>`;
  });
  writePrivate(xml, "<testsuite>\n" + rows.join("\n") + "\n</testsuite>\n");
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
  const { version, recorded, sources, dropped, opened = {} } = plan;
  const workdays = "rotate" in plan;
  if (version !== (workdays ? 2 : 1) || (workdays && !(Number.isInteger(plan.rotate) && plan.rotate > 1)) ||
      !Number.isInteger(recorded) || !sources || !dropped || !opened ||
      typeof sources !== "object" || typeof dropped !== "object" || typeof opened !== "object" ||
      Array.isArray(sources) || Array.isArray(dropped) ||
      Object.entries(dropped).some(([test, ids]) => !Object.hasOwn(sources, test) || !Array.isArray(ids) ||
        !ids.length || ids.some(id => typeof id !== "string" || id in dropped || !Object.hasOwn(sources, id)))) {
    throw invalid;
  }
  return plan;
}

// Every test that was left out needs its covering tests to pass in this very run.
function checkCovers(plan, cases) {
  const missing = new Map();
  for (const { test, outcome } of cases.values()) {
    for (const id of outcome === "omitted" ? plan.dropped[test] : []) {
      const row = cases.get(id);
      if (row?.outcome !== "passed") missing.set(id, row?.outcome || "did not run");
      else if (row.source !== plan.sources[id]) missing.set(id, "changed during the run");
    }
  }
  if (missing.size) {
    const names = [...missing].map(([id, reason]) => `\n  ${decodeURIComponent(id)} ${reason}`).join("");
    throw new Error(`A covering test did not pass. Run the full suite without --daily.${names}`);
  }
}

// The same rule as rotation.py. Weekends keep the number of Friday.
function rotate(plan) {
  plan.day = process.env.LESSTESTS_DAY || new Date().toISOString().slice(0, 10);
  const days = Date.parse(plan.day + "T00:00:00Z") / 864e5;
  if (!Number.isInteger(days) || new Date(days * 864e5).toISOString().slice(0, 10) !== plan.day) {
    throw new Error("Expected LESSTESTS_DAY as a date such as 2026-12-28.");
  }
  const monday = days + 719162;
  const number = Math.floor(monday / 7) * 5 + Math.min(monday % 7, 4);
  plan.due = {};
  for (const [test, owners] of Object.entries(plan.dropped)) {
    const turn = parseInt(require("node:crypto").createHash("sha256").update(test).digest("hex").slice(0, 8), 16);
    if ((turn + number) % plan.rotate) continue;
    plan.due[test] = owners;
    delete plan.dropped[test];
  }
}

function dailySummary(plan, cases) {
  const rows = [...cases.values()];
  const ran = rows.filter(row => ["passed", "failed"].includes(row.outcome));
  const omitted = rows.filter(row => row.outcome === "omitted");
  const changed = rows.filter(row => !row.source || row.source !== plan.sources[row.test]);
  const hours = Math.max(0, Math.floor((Date.now() / 1000 - plan.recorded) / 3600));
  console.log(`lesstests: ${ran.length} ran, ${omitted.length} left out, ${changed.length} new or changed, ` +
    `recording ${Math.floor(hours / 24)}d ${hours % 24}h old`);
  if (plan.rotate) {
    const same = id => cases.has(id) && !changed.includes(cases.get(id));
    const turns = Object.entries(plan.due).filter(([test, owners]) => [test, ...owners].every(same));
    console.log(`${turns.length} of these ran because it was their turn. ` +
      `Repeat this choice with LESSTESTS_DAY=${plan.day}.`);
  }
  if (!rows.length) throw new Error("No tests reported. Check the runner configuration.");
  checkCovers(plan, cases);
}

function begin(log, fresh) {
  if (fresh && fs.existsSync(log)) throw new Error("Use a fresh recording folder.");
  const flag = fresh ? "wx" : "w";
  writePrivate(log + ".status", "started\n", flag);
  writePrivate(log, "", flag);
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
  const { positionals: [runner, ...args], values } = parseArgs({
    allowPositionals: true, options: {
      marks: { type: "string" }, file: { type: "string" }, report: { type: "string" }, daily: { type: "string" },
      "in-process": { type: "string" }, urls: { type: "string" }, "url-env": { type: "string", default: "API_URL" },
    },
  });
  const { marks, file, daily, urls, "url-env": variable, report: xml, "in-process": direct } = values;
  if ([marks, file, daily, direct].filter(Boolean).length !== 1 || (xml && !file)) {
    throw new Error("Use --in-process DIR, --marks PATH, --daily PATH or --file PATH [--report PATH]");
  }
  if (!["mocha", "jest", "vitest", "node", "bun", "deno", "playwright"].includes(runner)) throw Error("Unknown runner " + runner);
  if (runner === "jest" && !file && args.some(arg => /^--output-?file(=|$)/i.test(arg))) {
    throw Error("Remove --outputFile because lesstests needs the Jest JSON report to check every test file.");
  }
  const [major, minor] = process.versions.node.split(".").map(Number);
  if (direct && !["bun", "deno"].includes(runner) && (major < 22 || minor < { 22: 12, 23: 2 }[major])) {
    throw Error("Use Node 22.12 or newer with --in-process. Older versions send no event for an HTTP request.");
  }
  const empty = file && !fs.readFileSync(file, "utf8").trim();
  let inputs = args;
  if (!empty && runner === "node") inputs = distinct(args);
  if (!empty && runner === "bun") inputs = distinct(args, "Bun test");
  if (!empty && runner === "deno") inputs = require("./deno-run.cjs").inputs(args, distinct);
  if (["bun", "deno"].includes(runner) && (daily || urls)) throw Error("Use " + runner + " without --daily or --urls.");
  if (daily && runner === "playwright") throw new Error("Playwright does not support --daily.");
  if (daily && args.some(arg => /^--watch(All)?(=true)?$/.test(arg) || arg === "-w" && runner !== "jest")) {
    throw Error("Remove --watch because a daily run must see every covering test pass.");
  }
  const plan = daily && readDaily(daily);
  if (plan?.rotate) rotate(plan);
  process.env.LESSTESTS_DAILY = "";
  const proxies = urls ? urls.split(",") : [];
  if (urls && (!marks || proxies.length < 2 || new Set(proxies).size !== proxies.length || proxies.includes(""))) {
    throw new Error("Use the distinct proxy URLs printed by watch with --marks.");
  }
  process.env.LESSTESTS_URLS = urls || "";
  process.env.LESSTESTS_URL_ENV = variable;
  if (urls) process.env[variable] = proxies[0];
  process.env.LESSTESTS_EXCHANGES = "";
  if (direct) {
    if (runner === "playwright") throw new Error("Use mocha, jest, vitest, node, bun or deno in process");
    fs.mkdirSync(direct, { recursive: true });
    const log = path.resolve(direct, "exchanges.jsonl");
    begin(log, true);
    process.env.LESSTESTS_EXCHANGES = log;
    process.env.LESSTESTS_FETCH = require.resolve("./fetch-app.cjs");
  }
  const temp = !marks && !direct && fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-"));
  try {
    const output = marks ? path.resolve(marks) : path.resolve(direct || temp, "marks.jsonl");
    if (plan) {
      const { RULE, edited } = require("./helpers.cjs"), changed = edited(process.cwd(), plan.opened || {});
      if (changed) {
        console.log(changed === RULE
          ? "All tests run, since this plan comes from an older lesstests and can miss changed files. Record again with LESSTESTS_SOURCES=1 and make a new plan."
          : `All tests run, since ${changed} changed or cannot be followed.`);
        plan.sources = {};
        plan.dropped = {};
      }

      // Workers must use the exact plan we checked, even if the original file changes.
      process.env.LESSTESTS_DAILY = path.join(temp, "daily.json");
      writePrivate(process.env.LESSTESTS_DAILY, JSON.stringify({ ...plan, unchanged: [] }));
    }
    process.env.LESSTESTS_MARKS = output;
    process.env.LESSTESTS_FILE = file ? path.resolve(file) : "";
    process.env.LESSTESTS_RUNNER = runner;
    if (file || daily) writePrivate(output, "");
    else begin(output, !!direct);
    if (empty) return report(new Map(), file, xml);
    const helpers = !file && !daily && process.env.LESSTESTS_SOURCES === "1" && ["mocha", "jest", "vitest"].includes(runner) &&
      new (require("./helpers.cjs").Helpers)(runner, args);
    let status;
    try {
      status = await run(runner, inputs, urls ? proxies.length - 1 : 0);
    } catch (cause) {
      if (plan) try { checkCovers(plan, results(output)); } catch (error) { throw Error(error.message, { cause }); }
      throw cause;
    }
    const cases = results(output);
    const failed = [...cases.values()].some(row => row.outcome === "failed");
    if (status && !failed) {
      const hint = file && runner === "playwright" ? " A rerun needs Playwright 1.61 or newer." : "";
      throw new Error("The runner failed outside a test." + hint);
    }
    if (file) report(cases, file, xml);
    else if (plan) dailySummary(plan, cases);
    else {
      if (!fs.statSync(output).size) throw Error("No test marks. Check the runner setup and test paths.");
      if (helpers) writePrivate(output, helpers.add(output));
      if (direct) await finish(process.env.LESSTESTS_EXCHANGES);
      await finish(output);
      if (failed) console.error("Some tests failed, but the recording is complete and lesstests join can read it.");
    }
    process.exitCode = status || Number(failed);
  } catch (error) {
    const output = process.env.LESSTESTS_MARKS;
    if (xml && output && fs.existsSync(output) && unfinished(output, file)) error.stopped = true;
    throw error;
  } finally {
    if (temp) fs.rmSync(temp, { recursive: true, force: true });
  }
}

main().catch(error => {
  // Repair reads the reason in the last line and stops at code 78, the REFUSED of the other wrappers.
  const refused = process.argv.includes("--report") && !error.stopped;
  console.error(refused ? String(error) : error);
  process.exitCode = refused ? 78 : 1;
});
