const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");

const SCRIPT = /\.[cm]?[jt]sx?$/;
const TEST = /\.(test|spec)\.[cm]?[jt]sx?$/;
const DATA = /\.(json|ya?ml|csv)$/;
const SETTING = /\.(jsonc?|ya?ml|opts)$/;
const SIDE = /^(__mocks__|__fixtures__)$|(^|[-_.])(__)?(tests?|specs?|e2e)(__)?([-_.]|$)/i;
const SKIP = /^(\..*|node_modules|dist|build|coverage)$/;
const ENTRY = /(^|[\\/])(index|app|main|server)\.[cm]?[jt]sx?$/;
const ENDS = ["", ".js", ".cjs", ".mjs", ".jsx", ".ts", ".cts", ".mts", ".tsx", ".json", ".d.ts"];
const SETTINGS = {
  jest: "jest.config.{js,ts,cjs,mjs,cts,json} package.json#jest",
  mocha: ".mocharc.{js,cjs,mjs,yaml,yml,jsonc,json} package.json#mocha test/mocha.opts",
  vitest: ["vitest.config", "vite.config", "vitest.workspace"].map(name => name + ".{ts,mts,cts,js,mjs,cjs,json}").join(" "),
};

// Before "from" stands a brace, a star, a comment or a name after import, export or as. Other text is no import.
const IMPORT = /(?:(?:[}*/]|\b(?:import|export)(?:\s+\w+)?\s+[^\s"'`;(){},]+|\bas\s+[^\s"'`;(){},]+)\s*\bfrom|\bimport)\s*["']([^"'\n]+)["']|\b(?:require|import)\s*\(\s*(["'`])([^"'`\n$]+)\2\s*[,)]/g;

// The guide asks for a require of LESSTESTS_FETCH in a test helper. That names our own recorder, which no project edits.
const COMPUTED = /(?<![.\w$])(?:require|import)\s*\(\s*(?!process\.env\.LESSTESTS_FETCH!?\s*\))(?!(["'`])[^"'`\n$]*\1\s*[,)])[^)\s]|\bimport\.meta\.glob|\brequire\.context/;
const NAME = /(["'`])((?:\\.|(?!\1)[^\\\n])*)\1/g;

const hash = data => require("node:crypto").createHash("sha256").update(data).digest("hex");
const read = file => { try { return fs.readFileSync(file, "utf8"); } catch { return ""; } };
const isFile = file => { try { return !!fs.statSync(file, { throwIfNoEntry: false })?.isFile(); } catch { return false; } };
const part = name => { try { return JSON.parse(read(name.split("#")[0]))[name.split("#")[1]]; } catch { /* No such part. */ } };

function* walk(folder) {
  if (!fs.existsSync(folder)) return;
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    const file = path.join(folder, entry.name);
    if (entry.isDirectory()) { if (!SKIP.test(entry.name)) yield* walk(file); } else if (isFile(file)) yield file;
  }
}

// OpenedFiles.digest in lesstests_marks.py must give the same hash, since daily --check runs without Node.
function digest(root, name) {
  const target = path.join(root, name.replace(/\/\*\*$/, ""));
  if (name.endsWith("/**")) {
    const names = [...walk(target)].map(file => path.relative(root, file).split(path.sep).join("/"));
    return hash(names.filter(file => DATA.test(file) || file.includes("__mocks__/")).sort().join("\0"));
  }
  if (isFile(target) && fs.realpathSync(target).startsWith(fs.realpathSync(root) + path.sep)) {
    return hash(Buffer.concat([Buffer.from("file\0"), fs.readFileSync(target)]));
  }
  const value = name.includes("package.json#") && part(target);
  return hash(value ? "part\0" + JSON.stringify(value) : "missing");
}

const edited = (root, opened) => Object.keys(opened).find(name => digest(root, name) !== opened[name]);

// Finds what the tests of a recording use besides their own file and the application.
class Helpers {
  constructor(runner, args, root = process.cwd()) {
    Object.assign(this, { runner, args, root, opened: {}, codes: new Map(), found: new Map(), packages: new Map(), bases: new Map() });
    this.files = [...walk(root)];
    this.all = new Set(this.files);
    const paths = ["tsconfig.json", "jsconfig.json"].map(name => read(path.join(root, name))).join("\n");
    this.aliases = [...paths.matchAll(/"([^"*]+)\*?"\s*:\s*\[\s*"([^"*]+)\*?"/g)].map(match => match.slice(1));
    this.side = new Set(this.files.filter(file => TEST.test(file) || this.folder(file)));

    // Hash before the run. An edit while the tests run must not look like the recorded file.
    this.before = new Map([...this.side].map(file => [file, digest(root, this.name(file))]));
    for (const file of this.side) this.bases.set(path.basename(file), [...this.bases.get(path.basename(file)) || [], file]);
  }

  name(file) { return path.relative(this.root, file).split(path.sep).join("/"); }

  folder(file) {
    const parts = path.relative(this.root, file).split(path.sep);
    const place = parts.slice(0, -1).findIndex(name => SIDE.test(name));
    return place < 0 ? undefined : path.join(this.root, ...parts.slice(0, place + 1));
  }

  // Follows the ways in which Node, TypeScript and the bundlers complete a path.
  find(target) {
    if (this.found.has(target)) return this.found.get(target);
    const stem = target.replace(/\.([cm]?)jsx?$/, ".$1ts");
    const names = [...ENDS.map(end => target + end), stem, stem + "x"];
    let file = names.find(name => this.all.has(name)) || names.find(isFile);
    if (!file && fs.existsSync(target)) {
      const main = path.join(target, part(path.join(target, "package.json#main")) || "index");
      if (main !== target) file = this.find(main);
    }
    this.found.set(target, file);
    return file;
  }

  resolve(from, spec) {
    const plain = spec.replace(/\?.*$/, "");
    if (plain.startsWith(".")) return this.find(path.resolve(path.dirname(from), plain));
    const rest = plain.replace(/^(<rootDir>|[@~]\/|#)\/*/, "");
    const alias = this.aliases.filter(([start]) => plain.startsWith(start)).map(([start, folder]) => folder + plain.slice(start.length));
    return [...alias, rest, "src/" + rest].map(name => this.find(path.resolve(this.root, name))).find(Boolean);
  }

  installed(from, spec) {
    const name = spec.split("/").slice(0, spec.startsWith("@") ? 2 : 1).join("/"), key = path.dirname(from) + "\0" + name;
    if (!this.packages.has(key)) {
      const places = createRequire(from).resolve.paths(spec);
      this.packages.set(key, /^(node|bun|data|https?|virtual):/.test(spec) || !places ||
        places.some(place => [name, "@types/" + name].some(own => fs.existsSync(path.join(place, own)))));
    }
    return this.packages.get(key);
  }

  // Gives the text of a script, the files it imports and the imports that nobody can follow without running it.
  code(file) {
    if (!this.codes.has(file)) {
      const text = SCRIPT.test(file) ? read(file).replace(/^\s*(\/\/|\*).*$/gm, "") : "";
      const found = { text, files: [], lost: COMPUTED.test(text) ? ["a computed import"] : [] };
      for (const match of text.matchAll(IMPORT)) {
        const spec = match[1] ?? match[3], target = this.resolve(file, spec);
        if (target) found.files.push(target);
        else if (/^[\w@.~#/][^\s()$]*$/.test(spec) && (spec.startsWith(".") || !this.installed(file, spec))) found.lost.push(spec);
      }
      this.codes.set(file, found);
    }
    return this.codes.get(file);
  }

  // Settings can name any file. A test or a helper can also name a file of the test folders, such as a mock or an SQL file.
  names(file) {
    const setting = this.settings.has(file);
    const text = file.includes("package.json#") ? JSON.stringify(part(file)) : setting && !SCRIPT.test(file) ? read(file) : "";
    const words = SCRIPT.test(file) ? [...this.code(file).text.matchAll(NAME)].map(match => match[2]) : text.split(/[\s"',[\]{}]+/);
    const found = [];
    for (const word of new Set(words)) {
      if (!/^\.|\/|\.\w+$/.test(word) || word.length > 300) continue;
      const places = [this.root, path.dirname(file)].map(base => path.resolve(base, word));
      const near = /^[.<]/.test(word) ? this.resolve(file, word) : undefined;
      found.push(...[near, ...places].filter(target => this.side.has(target) || setting && this.all.has(target)));
      if (!SCRIPT.test(word)) found.push(...this.bases.get(path.posix.basename(word)) || []);
      if (near) found.push(path.join(path.dirname(near), "__mocks__", path.basename(near)));
    }
    return found.filter(target => this.all.has(target) && !/\.(db|sqlite3?|log)$/.test(target));
  }

  reach(seeds, uses, allowed = () => true) {
    const seen = new Set(seeds);
    for (const file of seen) for (const target of uses(file)) if (allowed(target)) seen.add(target);
    return seen;
  }

  // Settings count in the working folder, above the tests and where an argument points.
  configure(tests) {
    const folders = new Set([this.root]), found = [];
    for (const file of tests) {
      for (let at = path.dirname(file); at.startsWith(this.root + path.sep); at = path.dirname(at)) folders.add(at);
    }
    for (const arg of this.args) {
      const target = path.resolve(this.root, arg.replace(/^-[^=]*=/, ""));
      if (!fs.existsSync(target) || tests.has(target)) continue;
      if (isFile(target)) found.push(target);
      else folders.add(target);
    }
    const names = SETTINGS[this.runner].replace(/(\S+)\{(.*?)\}/g, (_, start, ends) => ends.split(",").map(end => start + end).join(" "));
    for (const folder of folders) {
      for (const file of names.split(" ").map(name => path.join(folder, name))) {
        if (isFile(file) || part(file)) found.push(file);
        else if (folder === this.root) this.opened[this.name(file)] = hash("missing");
      }
    }
    return found;
  }

  // The application is every script that the tests do not reach, the usual entry files and all that those import.
  application(starts) {
    const uses = file => this.code(file).files;
    const reached = this.reach(starts, file => [...uses(file), ...this.side.has(file) || this.settings.has(file) ? this.names(file) : []]);
    const main = this.files.filter(file => SCRIPT.test(file) && !this.side.has(file) && !starts.includes(file) &&
      (!reached.has(file) || this.entry(file)));
    for (const key of ["main", "module", "bin", "exports", "scripts"]) {
      for (const word of (JSON.stringify(part(path.join(this.root, "package.json#" + key))) || "").split(/[\s"',[\]{}\\]+/)) {
        const target = word && this.find(path.resolve(this.root, word));
        if (target && SCRIPT.test(target) && !this.side.has(target) && !starts.includes(target)) main.push(target);
      }
    }
    return this.reach(main, uses);
  }

  // Such as src/index.ts of a package. A test server in support/server.js stays a helper.
  entry(file) {
    const folder = path.dirname(file).replace(/[\\/](src|lib|app)$/, "");
    return ENTRY.test(file) && this.all.has(path.join(folder, "package.json"));
  }

  // Put the files in the first row. A test file with an import that nobody can follow gets no hash.
  add(marks) {
    const rows = read(marks).split("\n").filter(Boolean).map(line => JSON.parse(line));
    const file = row => path.resolve(this.root, decodeURIComponent(row.test.split("#")[1].split("/")[0]));
    const tests = new Set(rows.map(file)), seeds = this.configure(tests);
    this.settings = new Set(seeds);
    const folders = new Set([path.join(this.root, "__mocks__"), ...[...tests].map(test => this.folder(test)).filter(Boolean)]);
    for (const folder of folders) this.opened[this.name(folder) + "/**"] = digest(this.root, this.name(folder) + "/**");
    for (const test of tests) seeds.push(path.join(path.dirname(test), "__snapshots__", path.basename(test) + ".snap"));
    for (const other of this.side) {
      if (![...folders].some(folder => other.startsWith(folder + path.sep))) continue;
      const text = SCRIPT.test(other) ? read(other) : "";
      const test = tests.has(other) || TEST.test(other) || /^\s*(describe|it|test|suite|context)(\.\w+)*\s*\(/m.test(text);

      // Mocha runs a hook outside a describe block for the tests of every file.
      const hook = this.runner === "mocha" && /^(before|after)(Each|All)?\s*\(/m.test(text);
      if (SCRIPT.test(other) ? !test || hook : DATA.test(other) || other.endsWith(".snap")) seeds.push(other);
    }
    const application = this.application([...tests, ...seeds]);
    const helper = target => this.side.has(target) || !application.has(target);
    const uses = target => [...this.code(target).files, ...this.names(target)];
    const used = this.reach([...seeds, ...[...tests].flatMap(uses).filter(helper)], uses, helper);
    for (const target of used) {
      const name = this.name(target);
      if (target.endsWith(".snap") && !isFile(target)) continue;
      this.opened[name] = !target.endsWith(".snap") && this.before.get(target) || digest(this.root, name);

      // No file has such a name, so the plan never sees it as unchanged.
      for (const spec of name.startsWith("..") ? ["outside"] : this.code(target).lost) this.opened[name + ": " + spec] = hash("unknown");
    }
    for (const row of rows) if (this.code(file(row)).lost.length) row.source = null;
    if (rows.length) rows[0].opened = this.opened;
    return rows.map(row => JSON.stringify(row) + "\n").join("");
  }
}

module.exports = { Helpers, edited };
