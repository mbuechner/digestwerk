const { test } = require("node:test");
const assert = require("node:assert/strict");
const { once } = require("node:events");
const { createServer } = require("./server");

test("serves readiness and the installed duration library", async (t) => {
  const server = createServer().listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => new Promise((resolve) => server.close(resolve)));
  const url = "http://127.0.0.1:" + server.address().port;
  assert.deepEqual(await (await fetch(url + "/ready")).json(), { ready: true });
  assert.deepEqual(await (await fetch(url)).json(), {
    minute: 60000,
    library: require("./package.json").dependencies.ms,
  });
  assert.equal((await fetch(url + "/missing")).status, 404);
});
