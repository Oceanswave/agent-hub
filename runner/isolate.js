// One subprocess per invocation. No library imports, environment grants or persistent state.
// The gateway treats every byte returned from this process as untrusted.
const lines = Deno.stdin.readable
  .pipeThrough(new TextDecoderStream())
  .getReader();
const enc = new TextEncoder();
let buffer = "";
async function receive() {
  while (!buffer.includes("\n")) {
    const { value, done } = await lines.read();
    if (done) throw new Error("Bridge closed");
    buffer += value;
  }
  const pos = buffer.indexOf("\n");
  const line = buffer.slice(0, pos);
  buffer = buffer.slice(pos + 1);
  return JSON.parse(line);
}
async function send(packet) {
  const bytes = enc.encode(JSON.stringify(packet) + "\n");
  let at = 0;
  while (at < bytes.length) at += await Deno.stdout.write(bytes.subarray(at));
}
const { code, names } = await receive();
const bindings = Object.create(null);
let pending = Promise.resolve();
for (const name of names) {
  bindings[name] = (args = {}) => {
    const call = pending.then(async () => {
      await send({ call: name, args });
      const answer = await receive();
      if ("error" in answer) throw new Error("Tool call failed");
      return answer.value;
    });
    pending = call.catch(() => {});
    return call;
  };
}
// All host-side checks are outside this process. The worker has no Deno grants.
// Suppress accidental logs. Results travel only via the explicit return.
globalThis.console = Object.freeze({
  log() {},
  warn() {},
  error() {},
  debug() {},
  info() {},
});
try {
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const script = new AsyncFunction("codemode", '"use strict";\n' + code);
  const value = await script(Object.freeze(bindings));
  await pending;
  await send({ result: value === undefined ? null : value });
} catch (err) {
  await send({
    error:
      err instanceof SyntaxError
        ? "Invalid JavaScript"
        : "Script failed or permission denied",
  });
}
