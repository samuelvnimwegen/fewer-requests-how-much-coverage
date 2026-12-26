const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

// Only parent tests register from the preload. Deno also reports each step at its own call site.
function reconcile(xml, marks, status) {
  const rows = fs.readFileSync(marks, "utf8").split("\n").filter(Boolean).map(line => JSON.parse(line));
  if (!rows.length && !process.env.LESSTESTS_FILE) throw Error("No Deno test marks for this file.");
  const last = new Map(rows.map(row => [row.test, row]));
  const report = fs.readFileSync(xml, "utf8").trimEnd();
  const parent = /<testcase name="([^"]*)" classname="[^"]*[/\\]deno-register\.cjs"[^>]*>([\s\S]*?)<\/testcase>/g;
  const cases = [...report.matchAll(parent)];
  if (!report.endsWith("</testsuites>") || !/<testsuites\b[^>]* errors="0"/.test(report) || last.size !== cases.length) {
    throw Error("Incomplete Deno test report.");
  }
  let failed = false;
  let index = 0;
  for (const row of last.values()) {
    const [, title, body] = cases[index++];
    const name = title.replace(/&(amp|quot|apos|lt|gt);/g, (_, key) =>
      ({ amp: "&", quot: '"', apos: "'", lt: "<", gt: ">" })[key]);
    if (row.error || !["passed", "failed"].includes(row.outcome) || body.includes("<skipped") ||
        row.test.split("/").at(-1).split("@")[0] !== encodeURIComponent(name)) {
      throw Error("Deno tests did not match their report.");
    }
    // A failed step can leave the parent callback's promise fulfilled.
    if (body.includes("<failure")) row.outcome = "failed";
    failed ||= row.outcome === "failed";
  }
  if (status !== Number(failed)) throw Error("Deno failed outside a test.");
  fs.appendFileSync(process.env.LESSTESTS_MARKS, rows.map(row => JSON.stringify(row) + "\n").join(""));
}

exports.inputs = function (args) {
  const flags = args.filter(arg => /^--allow-env=[A-Za-z0-9_]+(,[A-Za-z0-9_]+)*$/.test(arg) ||
    ["--no-check", "--no-lock", "--node-modules-dir=none"].includes(arg));
  const files = args.filter(arg => !flags.includes(arg)).map(file => fs.realpathSync(file));
  if (!files.length || new Set(files).size !== files.length || files.some(file => !fs.statSync(file).isFile())) {
    throw Error("Pass distinct Deno test files after --");
  }
  return { flags, files };
};

exports.run = function ({ flags, files }) {
  let status = 0;
  for (const file of files) {
    const dir = fs.mkdtempSync(path.join(require("node:os").tmpdir(), "lesstests-deno-"));
    try {
      const xml = path.join(dir, "results.xml"), marks = path.join(dir, "marks");
      const paths = (...list) => list.filter(Boolean).map(p => p.replaceAll(",", ",,")).join(",");
      const permissions = ["--allow-write=" + paths(marks, process.env.LESSTESTS_EXCHANGES)];
      permissions.push("--allow-env=LESSTESTS_*", "--allow-read=" + paths(__dirname, process.env.LESSTESTS_FILE));
      const child = spawnSync("deno", ["test", "--no-prompt", ...flags, ...permissions, "--preload",
        require.resolve("./deno.cjs"), "--junit-path", xml, file], {
        stdio: "inherit", env: { ...process.env, LESSTESTS_SOURCE: file, LESSTESTS_MARKS: marks },
      });
      if (child.error) throw child.error;
      reconcile(xml, marks, child.status);
      status ||= child.status;
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
  return status;
};
