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
const SHARED = " .env .env.local .env.test .env.test.local package.json#imports";
const BABEL = "babel.config.{js,cjs,mjs,cts,json} .babelrc .babelrc.{js,cjs,mjs,cts,json} package.json#babel .swcrc" + SHARED;
const SETTINGS = {
  jest: "jest.config.{js,ts,cjs,mjs,cts,json} package.json#jest " + BABEL,
  mocha: ".mocharc.{js,cjs,mjs,yaml,yml,jsonc,json} package.json#mocha test/mocha.opts " + BABEL,
  vitest: ["vitest.config", "vite.config", "vitest.workspace"].map(name => name + ".{ts,mts,cts,js,mjs,cjs,json}").join(" ") + SHARED,
};

// Before "from" stands a brace, a star, a comment or a name after import, export or as. Other text is no import.
const IMPORT = /(?:(?:[}*/]|\b(?:import|export)(?:\s+\w+)?\s+[^\s"'`;(){},]+|\bas\s+[^\s"'`;(){},]+)\s*\bfrom|\bimport)\s*["']([^"'\n]+)["']|\b(?:require|import|(?:require|import)Actual)\s*(?:<[^()]*>)?\(\s*(["'`])([^"'`\n$]+)\2\s*[,)]/g;

// The guide asks for a require of LESSTESTS_FETCH in a test helper. That names our own recorder, which no project edits.
const COMPUTED = /(?<![.\w$])(?:require|import)\s*\(\s*(?!process\.env\.LESSTESTS_FETCH!?\s*\))(?!(["'`])[^"'`\n$]*\1\s*[,)])[^)\s]|\bimport\.meta\.glob|\brequire\.context/;

// These copy the shape of a real module. A name that leads to no file can be a virtual module.
const MOCK = /\b(?:jest|vi)\s*\.\s*(?:(?:do)?mock|unstable_mockModule|(?:require|import)Mock|createMockFromModule)\s*(?:<[^()]*>)?\(\s*(?:import\s*\(\s*)?(["'`])([^"'`\n$]+)\1/gi;

// Another name for require, such as const load = createRequire(import.meta.url).
const LOADER = /(?<![\w$])([\w$]+)\s*(?::\s*[\w$.]+\s*)?=\s*(?:(?:\w+\.)?createRequire\s*\(|require\s*(?:[;,\n]|$))/g;
const LOADED = /(?:(?:(?<![\w$])[\w$]+|\brequire\s*\([^()]*\))\s*\.\s*)?\bcreateRequire\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*\(/g;

// In settings a path can be put together from the folder of the file and from texts.
const HERE = /^(?:typeof\s+__dirname\b[^?]*\?\s*__dirname\s*:.*|__dirname|import\.meta\.dirname|(?:[\w$]+\.)?dirname\s*\(\s*(?:[\w$]+\.)?fileURLToPath\s*\(\s*import\.meta\.url\s*\)\s*\))$/;
const PATHS = /(?:(?<![\w$])([\w$]+)\s*=\s*require\s*\(\s*|\bimport\s+(?:\*\s*as\s+)?([\w$]+)\s*(?:,\s*\{[^{}]*\}\s*)?\bfrom\s*)["'](?:node:)?path["']/g;
const BARE = /\{([^{}]*)\}\s*(?:=\s*require\s*\(\s*|from\s*)["'](?:node:)?path["']/g;
const nested = depth => depth ? `(?:[^()]|\\(${nested(depth - 1)}\\))*` : "[^()]*";
const CALL = `\\s*\\((${nested(5)})\\)`;
const PART = new RegExp(`(?:[^,()"'\`]|"[^"]*"|'[^']*'|\`[^\`]*\`|\\(${nested(4)}\\))+`, "g");

// A path with a filled in part, unless it only names a folder, a package or a report.
const FILLED = /^(?:\.{1,2}\/|<rootDir>|\$\{[^}]*\}\/[\w.-])(?!.*\.(?:xml|html?|txt|log|css|svg|map)$)/;

// The name of an alias stands before its folder.
const ALIAS = /(?:find\s*:\s*["']([^"'\n]+)["']\s*,\s*replacement|["']([^"'\n]+)["']|([\w$]+))\s*:\s*(?:(?:[\w$]+\.)?fileURLToPath\s*\(\s*)?$/;
const PLACE = /new\s+URL\s*\(\s*["']([^"'\n]+)["']\s*,\s*import\.meta\.url\s*\)/g;
// These settings only say where output goes.
const OUTPUT = new RegExp("\\b(?:cacheDirectory|cacheDir|coverageDirectory|reportsDirectory|output\\w+)[\"']?\\s*:\\s*(?:[\\w$.]+" + CALL + "|`[^`]*`|\"[^\"\\n]*\"|'[^'\\n]*')", "g");
const WORDS = /^(?:package|npm-shrinkwrap|[\w-]+[-.]lock|(?:ts|js)config[\w.-]*|README|CHANGELOG)\.\w+$/i;
const CONFIGS = /^(?:<rootDir>|\.)?\/?([^${}]*\*[^${}]*\/[^*/${}]+\.(?:[cm]?[jt]s|json))$/;
// The files behind these keys run with the tests. They are no settings, although some export an object.
const HOOKS = new RegExp("\\b(?:globalSetup|globalTeardown|setupFiles\\w*|testEnvironment|environment|transform|moduleNameMapper|resolver|runner|testRunner|testSequencer|snapshot\\w+|reporters?|require|file|alias)[\"']?\\s*:\\s*(?:\\[[^\\]]*\\]|\\{[^{}]*\\}|[\\w$.]+" + CALL + "|[^,\\n]+)", "g");
const EXPORTED = /\b(?:module\.exports\s*=|export\s+default)\s*(?:([{[]|(?:define|merge)\w+\s*\()|([\w$]+))/;

// An answer in an API description can have a field named file, but no text or list behind it.
const KEYS = /(?:^|[\s"'{,.])(?:setupFiles\w*|globalSetup|globalTeardown|presets?|extends|projects|require|spec|transform|moduleNameMapper)["']?\s*[:=]|(?:^|[\s"'{,.])(?:plugins|file|import|loader|node-option|testEnvironment|environment|reporters?|runner|testRunner)["']?\s*[:=]\s*["'[.-]/m;
const exported = text => {
  if (/\bexports\.\w+\s*=/.test(text) && KEYS.test(text)) return true;
  const [, plain, name] = text.match(EXPORTED) || [];
  return !!plain || !!name && new RegExp(`(?<![\\w$])${name.replaceAll("$", "\\$")}\\s*(?::[^=\\n]+)?=\\s*(?:[{[]|(?:define|merge)\\w+\\s*\\()`).test(text);
};
const ADDED = /["'`](?:\.{1,2}\/|<rootDir>)[^"'`\n]*["'`]\s*\+/;
const REPORT = /(^|\/)(\.[\w-]+|node_modules|dist|build|coverage)(\/|$)|\.(xml|html?|txt|log|css|svg|map)$/;
const NAME = /(["'`])((?:\\.|(?!\1)[^\\\n])*)\1/g;

const hash = data => require("node:crypto").createHash("sha256").update(data).digest("hex");
const read = file => { try { return fs.readFileSync(file, "utf8"); } catch { return ""; } };
const isFile = file => { try { return !!fs.statSync(file, { throwIfNoEntry: false })?.isFile(); } catch { return false; } };
const part = name => { try { return JSON.parse(read(name.split("#")[0]))[name.split("#")[1]]; } catch { /* No such part. */ } };

// The data of a database container belongs to another user. The tests cannot read such a folder either.
const entries = folder => { try { return fs.readdirSync(folder, { withFileTypes: true }); } catch (error) { if (error.code === "EACCES") return []; throw error; } };

// Follows a linked folder only inside a test folder. A link to a folder around it would never end.
function* walk(folder, side = false, above = []) {
  if (!fs.existsSync(folder) || !fs.statSync(folder).isDirectory()) return;
  const real = fs.realpathSync(folder);
  if (above.some(place => (place + path.sep).startsWith(real + path.sep))) return;
  for (const entry of entries(folder)) {
    const file = path.join(folder, entry.name), inside = side || SIDE.test(entry.name);
    if (isFile(file)) yield file;
    else if (!SKIP.test(entry.name) && (entry.isDirectory() || inside && entry.isSymbolicLink())) yield* walk(file, inside, [...above, real]);
  }
}

// OpenedFiles.digest in lesstests_marks.py must give the same hash, since daily --check runs without Node.
function digest(root, name) {
  const target = path.join(root, name.replace(/\/\*\*$/, ""));
  if (name.endsWith("/**")) {
    const names = [...walk(target, true)].map(file => path.relative(root, file).split(path.sep).join("/"));
    return hash(names.filter(file => DATA.test(file) || file.includes("__mocks__/")).sort().join("\0"));
  }
  if (isFile(target) && (name.startsWith("../") || fs.realpathSync(target).startsWith(fs.realpathSync(root) + path.sep))) {
    try { return hash(Buffer.concat([Buffer.from("file\0"), fs.readFileSync(target)])); } catch { return hash("missing"); }
  }
  const value = name.includes("package.json#") && part(target);
  return hash(value ? "part\0" + JSON.stringify(value) : "missing");
}

// Each plan names this, although no such file exists. A plan without it comes from a lesstests that missed files.
const RULE = "lesstests rule 3";
const edited = (root, opened) => RULE in opened ? Object.keys(opened).find(name => digest(root, name) !== opened[name]) : RULE;

// Finds what the tests of a recording use besides their own file and the application.
class Helpers {
  constructor(runner, args, root = process.cwd()) {
    Object.assign(this, { runner, args, root, opened: {}, codes: new Map(), found: new Map(), packages: new Map(), links: new Map(), bases: new Map(), mapped: [], declared: new Set(), loaded: new Set() });
    this.began = Date.now();
    this.files = [...walk(root)];
    this.all = new Set(this.files);
    const paths = ["tsconfig.json", "jsconfig.json"].map(name => read(path.join(root, name))).join("\n");
    this.aliases = [...paths.matchAll(/"([^"*]+)\*?"\s*:\s*\[\s*"([^"*]+)\*?"/g)].map(match => match.slice(1));
    this.side = new Set(this.files.filter(file => TEST.test(file) || this.folder(file)));

    // Hash before the run. An edit while the tests run must not look like the recorded file.
    this.before = new Map([...this.side].map(file => [file, digest(root, this.name(file))]));
    for (const file of this.files) if (this.side.has(file) || !SCRIPT.test(file) && /\.\w+$/.test(file)) this.bases.set(path.basename(file), [...this.bases.get(path.basename(file)) || [], file]);
  }

  name(file) { return path.relative(this.root, file).split(path.sep).join("/"); }

  // A link in a test folder can lead out of the project. We do not read what it leads to.
  outside(file) {
    return !this.far(file) && isFile(file) && !fs.realpathSync(file).startsWith(fs.realpathSync(this.root) + path.sep);
  }

  // Such as ../../jest.preset.js in a package of a larger repository.
  far(file) { return this.name(file).startsWith("../"); }

  // We read a file outside the project after the run. An edit during the run must not look like the recorded file.
  // A copy can keep the old mtime, but its ctime is new.
  late(file) { try { return fs.statSync(file).ctimeMs >= this.began; } catch { return false; } }

  // Outside the project a name can also stand for a report that a run writes.
  report(file) { return this.far(file) && !SCRIPT.test(file) && !path.basename(file).startsWith(".env") && REPORT.test(this.name(file).replace(/^(\.\.\/)+/, "")); }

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
    if (file && this.far(file) && !this.report(file) && !file.includes(path.sep + "node_modules" + path.sep)) this.all.add(file);
    this.found.set(target, file);
    return file;
  }

  resolve(from, spec) {
    const plain = spec.replace(/\?.*$/, "");
    for (const [pattern, folder] of this.mapped) {
      const target = pattern.test(plain) && this.setting(from, plain.replace(pattern, folder))[0];
      if (target) return target;
    }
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

  // The folder of a package of the same repository, which is a link in node_modules.
  linked(from, spec) {
    if (!/^@?\w/.test(spec)) return;
    const name = spec.split("/").slice(0, spec.startsWith("@") ? 2 : 1).join("/"), key = path.dirname(from) + "\0" + name;
    if (!this.links.has(key)) {
      const link = createRequire(from).resolve.paths(spec)?.map(place => path.join(place, name)).find(place => fs.existsSync(place));
      const real = link && fs.realpathSync(link);
      this.links.set(key, real?.includes(path.sep + "node_modules" + path.sep) ? undefined : real);
    }
    return this.links.get(key);
  }

  // The files of the linked packages that only the tests use. A package with a server or a start command is an application.
  shared(users, application) {
    const files = folder => [...walk(folder)].filter(file => (SCRIPT.test(file) || SETTING.test(file) || DATA.test(file)) && !TEST.test(file));
    const links = seeds => [...seeds].flatMap(file => this.code(file).links).filter(folder => !(this.root + path.sep).startsWith(folder + path.sep));
    const further = folder => links(files(folder));
    const found = this.reach(links(users), further);
    if (!found.size) return found;

    // A package for tests can hold a mock server. We know it by a word such as test in the name of its folder.
    const started = folder => !SIDE.test(path.basename(folder)) && (Object.keys(part(path.join(folder, "package.json#scripts")) || {}).some(name => /^(start|serve)(:|$)/.test(name)) || files(folder).some(file => /^(src[\\/])?(app|main|server)\.[cm]?[jt]sx?$/.test(path.relative(folder, file)) || /\.listen\s*\((?!\s*(?:\)|0\s*[,)]|\{\s*onUnhandledRequest))/.test(this.code(file).text)));
    const used = this.reach(links(application), further), left = [...found].filter(folder => !used.has(folder) && started(folder));
    if (left.length) console.error(`The daily plan does not see changes of these linked packages, since they look like applications: ${left.map(folder => this.name(folder)).sort().join(", ")}`);
    const own = this.reach([...used, ...left], further);
    return this.reach([...found].filter(folder => !own.has(folder)).flatMap(files), file => this.code(file).files.filter(target => this.far(target)), target => !application.has(target));
  }

  // Gives the text of a script, the files it imports and the imports that nobody can follow without running it.
  code(file) {
    if (!this.codes.has(file)) {
      let text = SCRIPT.test(file) ? read(file).replace(/^\s*(\/\/|\*).*$/gm, "").replace(LOADED, "require(") : "";
      for (const [, name] of text.matchAll(LOADER)) {
        if (name !== "require") text = text.replaceAll(new RegExp(`(?<![.\\w$])${name.replaceAll("$", "\\$")}\\s*\\(`, "g"), "require(");
      }
      const found = { text, files: [], links: [], lost: COMPUTED.test(text) ? ["a computed import"] : [] };
      for (const match of text.matchAll(IMPORT)) {
        const spec = match[1] ?? match[3], target = this.resolve(file, spec);
        if (target) found.files.push(target);
        else if (this.linked(file, spec)) found.links.push(this.linked(file, spec));
        else if (/^[\w@.~#/][^\s()$]*$/.test(spec) && (spec.startsWith(".") || !this.installed(file, spec))) found.lost.push(spec);
      }
      for (const match of text.matchAll(MOCK)) found.files.push(...[this.resolve(file, match[2])].filter(Boolean));
      this.codes.set(file, found);
    }
    return this.codes.get(file);
  }

  // Gives the files among these. A folder outside the project can be a project with settings of its own, so that is lost.
  inside(targets, lost, word) {
    const near = targets.filter(target => !this.report(target));
    const folder = target => this.far(target) && fs.existsSync(target) && !isFile(target);
    const found = near.filter(target => !folder(target)).map(target => this.find(target)).filter(target => this.all.has(target));
    if (!found.length && lost && near.some(target => folder(target) && !this.root.startsWith(target + path.sep)) && !lost.includes(word)) lost.push(word);
    return found;
  }

  // Settings name files from the root folder that they set, from their own folder or from the working folder.
  setting(file, word, lost) {
    const plain = word.replace(/^(<rootDir>)?\/+/, "");
    if (!plain) return [];
    const near = [path.dirname(file), this.root, ...this.declared];
    const bases = /^[.<]/.test(word) ? [...new Set([...near, ...this.roots])] : near;
    const names = this.runner === "jest" ? [plain, plain + "/jest-preset"] : [plain];
    const found = this.inside(bases.flatMap(base => names.map(name => path.resolve(base, name))), lost, word);
    if (found.length) return found;

    // A package of the same project is a link in node_modules.
    if (/^@?\w/.test(plain)) {
      const load = createRequire(file);
      if (!this.linked(file, plain)) return [];
      const real = names.flatMap(name => { try { return [fs.realpathSync(load.resolve(name))]; } catch { return []; } });
      const targets = this.inside(real, lost, word);
      for (const target of targets) this.loaded.add(target);
      if (!real.length) lost?.push(word);
      return targets;
    }
    return [];
  }

  // Gives the paths that a script puts together. In settings one that depends on more than texts can lead anywhere.
  joined(file, setting) {
    const { lost } = this.code(file), text = this.code(file).text.replace(setting ? OUTPUT : "", ""), names = [...text.matchAll(PATHS)].map(match => (match[1] || match[2]) + "\\s*\\.\\s*(?:posix\\s*\\.\\s*)?");
    names.push("require\\s*\\(\\s*[\"'](?:node:)?path[\"']\\s*\\)\\s*\\.\\s*");
    const bare = [...text.matchAll(BARE)].flatMap(match => match[1].match(/\b(join|resolve)\b(?!\s*(?::|as\b))/g) || []);
    const start = `(?<![.\\w$])(?:(?:${names.join("|").replaceAll("$", "\\$&")})(?:join|resolve)${bare.map(name => "|" + name).join("")})`;
    const values = new Map([...text.matchAll(/\b(?:const|let|var)\s+([\w$]+)\s*=\s*([^;\n]+)/g)].map(match => match.slice(1)));
    const value = (code, depth = 0) => {
      const plain = code.trim();
      if (HERE.test(plain)) return path.dirname(file);
      if (/^process\.cwd\(\)$/.test(plain)) return this.root;
      if (/^(["'`])[^"'`$]*\1$/.test(plain)) return plain.slice(1, -1);
      if (depth > 5) return;
      if (values.has(plain)) return value(values.get(plain), depth + 1);
      const call = plain.match(new RegExp(`^${start}${CALL}$`));
      const parts = call?.[1].match(PART)?.filter(part => part.trim()).map(part => value(part, depth + 1));
      return parts?.every(part => part !== undefined) ? path.join(...parts) : undefined;
    };
    const found = [];
    if (setting && ADDED.test(text) && !lost.includes("a computed path")) lost.push("a computed path");
    for (const { 0: call, index } of text.matchAll(new RegExp(start + CALL, "g"))) {
      if (/\btmpdir\s*\(/.test(call)) continue;
      const target = value(call);
      if (setting) this.alias(file, text.slice(0, index), target);
      if (setting && target !== undefined && /\b(?:rootDir|root)["']?\s*:\s*$/.test(text.slice(0, index).slice(-40))) this.declared.add(path.resolve(path.dirname(file), target));
      if (target !== undefined) {
        const places = [path.dirname(file), this.root].map(base => path.resolve(base, target));
        found.push(...setting ? this.inside(places, lost, target) : places);
      } else if (setting && !lost.includes("a computed path")) lost.push("a computed path");
    }
    for (const { 1: target, index } of setting ? text.matchAll(PLACE) : []) this.alias(file, text.slice(0, index), target);
    return found;
  }

  // Such as "@kit": path.resolve(__dirname, "support") in the settings of Vite.
  alias(file, before, target) {
    const match = before.slice(-200).match(ALIAS), name = match?.slice(1).find(Boolean);
    if (!name || target === undefined) return;
    const folder = this.name(path.resolve(path.dirname(file), target));
    this.mapped.push([new RegExp(`^${name.replace(/[^\w/]/g, "\\$&").replace(/\/$/, "")}(/.*)?$`), `<rootDir>/${folder}$1`]);
  }

  // Such as "#kit/*": "./support/*" in package.json. Of a choice between conditions the first one with a file counts.
  imports() {
    const texts = value => typeof value === "string" ? [value] : Object.values(value || {}).flatMap(texts);
    for (const [name, value] of Object.entries(part(path.join(this.root, "package.json#imports")) || {})) {
      const pattern = new RegExp("^" + name.replace(/[^\w/*]/g, "\\$&").replace("*", "(.*)") + "$");
      for (const target of texts(value)) if (target.startsWith("./")) this.mapped.push([pattern, "<rootDir>/" + target.slice(2).replace("*", "$1")]);
    }
  }

  // A base config, a preset or a workspace names files just like the config that loads it.
  follow(seeds, tests) {
    this.settings = new Set(seeds.filter(file => !path.basename(file).startsWith(".env")));
    this.roots = new Set(seeds.map(file => path.dirname(file)));
    this.loaded = new Set(this.settings);
    this.imports();
    for (const file of this.settings) {
      const text = file.includes("package.json#") ? JSON.stringify(part(file)) : SCRIPT.test(file) ? this.code(file).text : read(file);
      for (const match of text.matchAll(/\b(?:rootDir|root)["']?\s*:\s*["']([^"'\n]+)["']/g)) this.declared.add(path.resolve(path.dirname(file), match[1]));
      for (const [, from, to] of text.matchAll(/(["'][^"'\n]+["'])\s*:\s*\[?\s*["']([^"'\n]*\$\d[^"'\n]*)["']/g)) {
        try { this.mapped.push([new RegExp(JSON.parse(`"${from.slice(1, -1)}"`)), to]); } catch { /* No pattern. */ }
      }

      const named = this.names(file), imported = this.code(file).files.filter(target => SCRIPT.test(target));

      // What the settings import is no application. They can also name a setup file, which exports no settings and can import the application.
      if (this.loaded.has(file)) for (const target of imported) this.loaded.add(target);
      const rest = text.replace(HOOKS, "");
      const further = target => this.loaded.has(target) || !this.entry(target) && !/^[tj]sconfig/.test(path.basename(target)) &&
        (rest.includes(path.basename(target).split(".")[0]) || path.basename(target).startsWith("jest-preset")) && (SETTING.test(target) ? KEYS.test(read(target)) : /config|preset|workspace/i.test(path.basename(target)) || exported(this.code(target).text));
      for (const target of [...imported, ...named]) {
        if (this.all.has(target) && !tests.has(target) && !target.endsWith("package.json") && further(target)) this.settings.add(target);
      }
    }
  }

  // Settings can name any file. A test or a helper can name a script of the test folders and any data file.
  names(file) {
    const setting = this.settings.has(file);
    const text = file.includes("package.json#") ? JSON.stringify(part(file)) : setting && !SCRIPT.test(file) ? read(file) : "";
    const script = SCRIPT.test(file) && this.code(file), { lost } = this.code(file);
    const words = script ? [...script.text.replace(setting ? OUTPUT : "", "").matchAll(NAME)].map(match => match[2]) : text.split(/[\s"',[\]{}]+/);
    const found = script ? this.joined(file, setting) : [];
    for (const target of found) if (this.far(target)) this.find(target);
    const beyond = new Set(found.filter(target => this.far(target) && this.all.has(target)).map(target => path.basename(target)));
    for (const word of new Set(words)) {
      if (setting && word.length < 300 && !/\s|:\/\//.test(word)) {
        const plain = word.replace(/\$\{\s*(__dirname|import\.meta\.dirname|process\.cwd\(\))\s*\}/g, ""), config = plain.match(CONFIGS)?.[1];
        if (config) found.push(...this.matches(config));
        else if (!plain.includes("${")) found.push(...this.setting(file, plain.replace(/^[\w-]+=/, ""), lost));
        else if (script && FILLED.test(plain) && !lost.includes("a computed path")) lost.push("a computed path");
      }
      if (!/^\.|\/|\.\w+$/.test(word) || word.length > 300) continue;

      // The text after __dirname + starts with a slash.
      const places = [this.root, path.dirname(file)].flatMap(base => [word, word.replace(/^\/+/, "")].map(name => path.resolve(base, name)));
      const near = /^[.<]/.test(word) ? this.resolve(file, word) : undefined;
      if (this.far(file) || /(^|\/)\.\.\//.test(word)) for (const place of places) this.find(place);
      found.push(...[near, ...places].filter(target => this.side.has(target)));
      if (near) found.push(path.join(path.dirname(near), "__mocks__", path.basename(near)));
      if (SCRIPT.test(word)) continue;

      // The folder can stand in another text. Tests often use "package.json" as a mere word.
      const name = path.posix.basename(word), exact = WORDS.test(word) ? [] : places.filter(target => this.all.has(target) && !SCRIPT.test(target) && /\.\w+$/.test(target));
      const same = this.bases.get(name) || [], other = same.filter(target => !this.side.has(target));
      found.push(...same.filter(target => this.side.has(target)));
      if (exact.length || WORDS.test(name)) found.push(...exact);
      else if (beyond.has(name)) continue;
      else if (this.far(file) && !setting && /\.(?!db|sqlite|log)\w*[a-z]\w*$/.test(name) && !lost.includes(name)) lost.push(name);
      else if (other.length <= 5) found.push(...other);
      else if (!lost.includes(name)) lost.push(name);
    }
    return found.filter(target => this.all.has(target) && !(setting ? /\.(db|sqlite3?|log|xml)$/ : /\.(db|sqlite3?|log)$/).test(target));
  }

  // Such as packages/*/jest.unit.js.
  matches(glob) {
    const pattern = new RegExp("^" + glob.replace(/[^\w/*-]/g, "\\$&").replace(/\*\*\/|\*+/g, match => match === "**/" ? "(?:.*/)?" : "[^/]*") + "$");
    return this.files.filter(target => !TEST.test(target) && pattern.test(this.name(target)));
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
      const named = path.resolve(this.root, arg.replace(/^-[^=]*=/, ""));
      const target = fs.existsSync(named) ? named : this.find(named);
      if (!target || tests.has(target)) continue;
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
    const main = this.files.filter(file => SCRIPT.test(file) && !this.side.has(file) && !starts.includes(file) && !this.loaded.has(file) &&
      (!reached.has(file) || this.entry(file)));
    for (const key of ["main", "module", "bin", "exports", "scripts"]) {
      for (const word of (JSON.stringify(part(path.join(this.root, "package.json#" + key))) || "").split(/[\s"',[\]{}\\]+/)) {
        const target = word && this.find(path.resolve(this.root, word));
        if (target && SCRIPT.test(target) && !this.side.has(target) && !starts.includes(target) && !this.loaded.has(target)) main.push(target);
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
    this.follow(seeds, tests);
    const folders = new Set([path.join(this.root, "__mocks__"), ...[...tests].map(test => this.folder(test)).filter(Boolean)]);

    // Jest and Vitest take the mock of a package from the folder of any root, without a path in the test.
    for (const file of this.runner === "mocha" ? [] : this.side) {
      const place = file.lastIndexOf(path.sep + "__mocks__" + path.sep);
      if (place >= 0) folders.add(file.slice(0, place) + path.sep + "__mocks__");
    }
    for (const folder of folders) this.opened[this.name(folder) + "/**"] = digest(this.root, this.name(folder) + "/**");
    for (const test of tests) seeds.push(path.join(path.dirname(test), "__snapshots__", path.basename(test) + ".snap"));
    for (const other of this.side) {
      if (![...folders].some(folder => other.startsWith(folder + path.sep))) continue;
      const text = SCRIPT.test(other) ? read(other) : "";

      // A method of a mock can have the name of a test function, such as context().
      const mock = /(^|\/)__mocks__\//.test(this.name(other));
      const test = tests.has(other) || !mock && (TEST.test(other) || /^\s*(describe|it|test|suite|context)(\.\w+)*\s*\(/m.test(text));

      // Mocha runs a hook outside a describe block for the tests of every file.
      const hook = this.runner === "mocha" && /^(before|after)(Each|All)?\s*\(/m.test(text);
      if (SCRIPT.test(other) ? !test || hook : DATA.test(other) || other.endsWith(".snap")) seeds.push(other);
    }
    const application = this.application([...tests, ...seeds]);
    const helper = target => this.side.has(target) || !application.has(target);
    const uses = target => [...this.code(target).files, ...this.names(target)];
    const used = this.reach([...seeds, ...[...tests].flatMap(uses).filter(helper)], uses, helper);
    for (const target of this.shared([...tests, ...used], application)) {
      this.opened[this.name(target)] ??= digest(this.root, this.name(target));
      if (this.late(target)) this.opened[this.name(target) + ": changed during the recording"] = hash("unknown");
    }
    for (const target of used) {
      const name = this.name(target);
      if (target.endsWith(".snap") && !isFile(target)) continue;

      // A new lib.js goes before lib/index.js.
      for (const end of /^index\.[cm]?[jt]sx?$/.test(path.basename(target)) ? [".js", ".ts"] : []) {
        const other = path.dirname(target) + end;
        if (!isFile(other)) this.opened[this.name(other)] = hash("missing");
      }
      this.opened[name] = !target.endsWith(".snap") && this.before.get(target) || digest(this.root, name);

      // No file has such a name, so the plan never sees it as unchanged.
      for (const spec of this.outside(target) ? ["outside"] : [...this.code(target).lost, ...this.far(target) && this.late(target) ? ["changed during the recording"] : []]) this.opened[name + ": " + spec] = hash("unknown");
    }
    for (const row of rows) if (this.code(file(row)).lost.length) row.source = null;
    const lost = [...tests].filter(test => this.code(test).lost.length);
    for (const test of lost.slice(0, 3)) console.error(`A daily run always takes ${this.name(test)}, since lesstests cannot follow this in it: ${this.code(test).lost[0]}`);
    if (lost.length > 3) console.error(`The same holds for ${lost.length - 3} other test files.`);
    if (rows.length) rows[0].opened = { ...this.opened, [RULE]: hash("missing") };
    return rows.map(row => JSON.stringify(row) + "\n").join("");
  }
}

module.exports = { Helpers, RULE, edited };
