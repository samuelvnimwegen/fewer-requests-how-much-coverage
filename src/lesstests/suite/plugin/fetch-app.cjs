const channel = require("node:diagnostics_channel").channel("lesstests.fetch");

// The app and its test runner can have separate module caches.
module.exports = handler => function (...args) {
  const call = {};
  channel.publish(call);
  const invoke = () => handler.apply(this, args);
  return call.record ? call.record(args[0], invoke) : invoke();
};
