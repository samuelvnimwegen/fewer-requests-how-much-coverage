const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

exports.inputs = function (args) {
  const files = args.map(file => fs.realpathSync(file));
  if (!files.length || new Set(files).size !== files.length || files.some(file => !fs.statSync(file).isFile())) {
    throw Error("Pass distinct Bun test files after --");
  }
  return files;
};

exports.run = function (files, results) {
  let status = 0;
  for (const file of files) {
    const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-bun-"));
    try {
      const xml = path.join(dir, "results.xml"), marks = path.join(dir, "marks");
      const child = spawnSync("bun", ["test", "--max-concurrency=1", "--preload", require.resolve("./bun.cjs"),
        "--reporter=junit", "--reporter-outfile=" + xml, file], {
        stdio: "inherit", env: { ...process.env, LESSTESTS_SOURCE: file, LESSTESTS_MARKS: marks },
      });
      if (child.error) throw child.error;
      if (![0, 1].includes(child.status)) throw Error("Bun test worker interrupted");
      // Bun's JUnit names can repeat. Use its totals to check the hook, never to identify tests.
      const report = fs.readFileSync(xml, "utf8").trimEnd();
      const root = report.match(/<testsuites [^>]+>/)?.[0] || "";
      const count = key => Number(root.match(new RegExp(' ' + key + '="(\\d+)"'))?.[1]);
      const rows = [...results(marks).values()].map(row => row.outcome);
      if (child.status && !rows.includes("failed")) throw Error("Bun failed outside a test.");
      if (!report.endsWith("</testsuites>") || count("tests") - count("skipped") !== rows.filter(x => x !== "skipped").length ||
          count("failures") !== rows.filter(x => x === "failed").length) {
        throw Error("Incomplete Bun test results. Check the hooks and test configuration.");
      }
      fs.appendFileSync(process.env.LESSTESTS_MARKS, fs.readFileSync(marks));
      status ||= child.status;
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
  return status;
};
