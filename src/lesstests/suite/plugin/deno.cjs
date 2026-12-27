const Marks = require("./marks.cjs");
const marks = new Marks();
const register = require("./deno-register.cjs");

// Deno registers a fresh callback for each parent. Its steps share that callback's window.
Deno.test = function (...args) {
  const options = args.find(arg => arg && typeof arg === "object") || {};
  const fn = args.find(arg => typeof arg === "function") || options.fn;
  const name = typeof args[0] === "string" ? args[0] : options.name ?? fn?.name;
  if (typeof fn !== "function" || !name || options.only || options.repeats) {
    throw Error("Use named Deno tests without only or repeats.");
  }
  const key = {};
  if (options.ignore || !marks.select(key, process.env.LESSTESTS_SOURCE, [name])) return;
  register({ ...options, name, async fn(context) {
    marks.start(key);
    try {
      await fn(context);
      marks.end(key, "passed");
    } catch (error) {
      marks.end(key, "failed");
      throw error;
    }
  } });
};
Deno.test.ignore = () => {};
addEventListener("unload", () => marks.write());
