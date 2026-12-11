import assert from "node:assert/strict";
import test from "node:test";

import { buildApiHeaders } from "../src/apiHeaders.js";
import { HttpEstimatorClient } from "../src/estimatorClient.js";

test("buildApiHeaders adds the service token when provided", () => {
  assert.deepEqual(buildApiHeaders({ serviceToken: "secret" }), {
    "Content-Type": "application/json",
    "X-Service-Token": "secret",
  });
});

test("buildApiHeaders omits the token when empty", () => {
  assert.deepEqual(buildApiHeaders(), { "Content-Type": "application/json" });
});

test("buildApiHeaders merges the router API key on top", () => {
  assert.deepEqual(
    buildApiHeaders({ serviceToken: "secret", extra: { "X-API-Key": "rk" } }),
    {
      "Content-Type": "application/json",
      "X-Service-Token": "secret",
      "X-API-Key": "rk",
    },
  );
});

const originalFetch = global.fetch;

test.afterEach(() => {
  global.fetch = originalFetch;
});

test("HttpEstimatorClient sends X-Service-Token on every request", async () => {
  let seenHeaders;
  global.fetch = async (url, init) => {
    seenHeaders = init.headers;
    return new Response(JSON.stringify({ available_versions: ["v1"] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const client = new HttpEstimatorClient({
    baseUrl: "http://api.test",
    serviceToken: "secret",
  });
  await client.getContext();

  assert.equal(seenHeaders["X-Service-Token"], "secret");
});

test("HttpEstimatorClient omits X-Service-Token without a token", async () => {
  let seenHeaders;
  global.fetch = async (url, init) => {
    seenHeaders = init.headers;
    return new Response(JSON.stringify({ available_versions: ["v1"] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const client = new HttpEstimatorClient({ baseUrl: "http://api.test" });
  await client.getContext();

  assert.equal(seenHeaders["X-Service-Token"], undefined);
});
