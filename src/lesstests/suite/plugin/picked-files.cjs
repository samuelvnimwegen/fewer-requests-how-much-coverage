// Load only the test files that hold a picked test. A suite can spend most of its time on loading the others.
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");

const name = file => encodeURIComponent(path.relative(process.cwd(), file));

// Name the files as the ids do. Without exactly one file for each name every file loads, and the check at the end
// tells which test is missing.
function picked() {
  const ids = fs.readFileSync(process.env.LESSTESTS_FILE, "utf8").split(/\r?\n/).filter(Boolean);
  const files = new Set(ids.map(id => id.slice(id.indexOf("#") + 1).split("/")[0]));
  try {
    const real = new Set([...files].map(file => fs.realpathSync(decodeURIComponent(file))));
    if (real.size === files.size) return files;
  } catch {}
}

// Jest calls this after its own choice of files, once per project. Jest 30 reads paths and older versions objects.
module.exports = paths => {
  const files = picked();
  const kept = files ? paths.filter(file => files.has(name(file))) : paths;
  return { filtered: [...kept, ...kept.map(test => ({ test }))] };
};

// Jest has room for one filter. If the project has its own or its config is unclear, every file loads.
module.exports.jestFlags = async (args, local) => {
  if (args.some(arg => /^--(filter|root-?dir|projects)(=|$)/i.test(arg)) || !picked()) return [];
  try {
    const options = { config: { type: "string", short: "c" } };
    const { values } = require("node:util").parseArgs({ args, strict: false, options });
    const core = createRequire(local.resolve("jest")).resolve("@jest/core");
    const { config } = await createRequire(core)("jest-config").readInitialOptions(values.config);
    if (config.filter) return [];
  } catch { return []; }

  // If the arguments of the user leave out every picked file, the check at the end must still tell so.
  return ["--filter=" + __filename, ...(args.includes("--passWithNoTests") ? [] : ["--passWithNoTests"])];
};

// The filter of the user can leave out a picked file. Then Vitest gets that filter and the check at the end is red.
module.exports.vitestFilter = async (ctx, filter) => {
  // Vitest can also filter by line, as in api.test.js:12.
  const files = filter.some(part => /:\d+$/.test(part)) ? undefined : picked();
  const found = files && await ctx.getRelevantTestSpecifications?.(filter).catch(() => []);
  const kept = new Set(found?.map(({ moduleId }) => moduleId).filter(file => files.has(name(file))));
  return kept.size === files?.size ? [...kept] : filter;
};
