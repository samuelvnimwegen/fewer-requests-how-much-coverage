// Deno uses this call site for parent cases. A step can point to the wrapper that calls the test body.
const test = Deno.test;
module.exports = definition => test(definition);
