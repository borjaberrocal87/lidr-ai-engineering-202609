import assert from "node:assert/strict";
import test from "node:test";

import { GraphEstimationError, HttpGraphEstimationClient } from "../src/graphEstimationClient.js";

const originalFetch = global.fetch;

test.afterEach(() => {
  global.fetch = originalFetch;
});

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function client() {
  return new HttpGraphEstimationClient({
    baseUrl: "http://api.test/",
    estimateApiKey: "estimate-key",
    timeoutMs: 1000,
  });
}

function capture(responseBody, status = 200) {
  const calls = [];
  global.fetch = async (url, options) => {
    calls.push({ url, options });
    return jsonResponse(status, responseBody);
  };
  return calls;
}

test("startStream posts to the streaming endpoint with the estimate key", async () => {
  const calls = capture({ estimation_id: "est-1", state: "running" });

  const body = await client().startStream("transcripción");

  assert.equal(calls[0].url, "http://api.test/api/v1/graph/estimate/stream");
  assert.equal(calls[0].options.method, "POST");
  assert.equal(calls[0].options.headers["X-API-Key"], "estimate-key");
  assert.deepEqual(JSON.parse(calls[0].options.body), { transcript: "transcripción" });
  assert.equal(body.state, "running");
});

test("startRun still posts to the blocking endpoint (alias path)", async () => {
  const calls = capture({ estimation_id: "est-1", state: "paused" });

  await client().startRun("transcripción");

  assert.equal(calls[0].url, "http://api.test/api/v1/graph/estimate/from-transcript");
});

test("resumeRunStream sends the decision to the resume-stream endpoint", async () => {
  const calls = capture({ estimation_id: "est-1", state: "running" });

  await client().resumeRunStream("est-1", { approved: true });

  assert.equal(calls[0].url, "http://api.test/api/v1/graph/estimate/est-1/resume-stream");
  assert.deepEqual(JSON.parse(calls[0].options.body), { decision: { approved: true } });
});

test("getProgress reads the progress endpoint", async () => {
  const calls = capture({ state: "running", activity: [] });

  await client().getProgress("est-1");

  assert.equal(calls[0].url, "http://api.test/api/v1/graph/estimate/est-1/progress");
  assert.equal(calls[0].options.method, "GET");
  assert.equal(calls[0].options.body, undefined);
});

test("a non-ok response becomes a GraphEstimationError with its detail", async () => {
  capture({ detail: "La ejecución no tiene ningún gate humano pendiente." }, 409);

  await assert.rejects(
    () => client().resumeRunStream("est-1", {}),
    (error) => {
      assert.ok(error instanceof GraphEstimationError);
      assert.equal(error.status, 409);
      assert.match(error.message, /gate humano pendiente/);
      return true;
    },
  );
});
