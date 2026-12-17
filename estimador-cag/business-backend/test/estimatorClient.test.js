import assert from "node:assert/strict";
import test from "node:test";

import {
  ConfigError,
  ConflictError,
  GuardrailError,
  HttpEstimatorClient,
  InputError,
  ProviderError,
  RateLimitedError,
  ServiceUnavailableError,
  UnauthorizedError,
  UnavailableError,
  httpStatusFor,
} from "../src/estimatorClient.js";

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

const client = () => new HttpEstimatorClient({ baseUrl: "http://api.test", timeoutMs: 1000 });

test("estimate returns the parsed body on 200", async () => {
  global.fetch = async () => jsonResponse(200, { result: { summary: "ok" }, prompt_version: "v1" });

  const body = await client().estimate({ description: "x" });

  assert.equal(body.prompt_version, "v1");
});

test("estimate maps 400 to GuardrailError with reason", async () => {
  global.fetch = async () =>
    jsonResponse(400, { detail: { reason: "pii", message: "Se detectó un email." } });

  await assert.rejects(client().estimate({ description: "x" }), (error) => {
    assert.ok(error instanceof GuardrailError);
    assert.equal(error.reason, "pii");
    return true;
  });
});

test("estimate maps 422 to InputError", async () => {
  global.fetch = async () => jsonResponse(422, { detail: "no válido" });

  await assert.rejects(client().estimate({ description: "x" }), InputError);
});

test("estimate maps 503 to ConfigError", async () => {
  global.fetch = async () => jsonResponse(503, { detail: "falta clave" });

  await assert.rejects(client().estimate({ description: "x" }), ConfigError);
});

test("estimate maps 502 to ProviderError", async () => {
  global.fetch = async () => jsonResponse(502, { detail: "proveedor" });

  await assert.rejects(client().estimate({ description: "x" }), ProviderError);
});

test("estimate maps a network failure to UnavailableError", async () => {
  global.fetch = async () => {
    throw new TypeError("fetch failed");
  };

  await assert.rejects(client().estimate({ description: "x" }), UnavailableError);
});

test("getContext returns the payload", async () => {
  global.fetch = async () =>
    jsonResponse(200, { available_versions: ["v1", "v2"], description_min_length: 20 });

  const context = await client().getContext();

  assert.deepEqual(context.available_versions, ["v1", "v2"]);
});

test("estimate maps 401 to UnauthorizedError", async () => {
  global.fetch = async () => jsonResponse(401, { detail: "Token de servicio inválido." });

  await assert.rejects(client().estimate({ description: "x" }), UnauthorizedError);
});

test("getContext maps 401 to UnauthorizedError (was ProviderError)", async () => {
  global.fetch = async () => jsonResponse(401, { detail: "Token de servicio inválido." });

  await assert.rejects(client().getContext(), UnauthorizedError);
});

test("estimate maps 429 to RateLimitedError", async () => {
  global.fetch = async () => jsonResponse(429, { detail: "Demasiadas peticiones." });

  await assert.rejects(client().estimate({ description: "x" }), RateLimitedError);
});

test("estimate maps 409 to ConflictError", async () => {
  global.fetch = async () => jsonResponse(409, { detail: "No hay un gate pendiente." });

  await assert.rejects(client().estimate({ description: "x" }), ConflictError);
});

test("estimate maps 503 with dependency reason to ServiceUnavailableError", async () => {
  global.fetch = async () =>
    jsonResponse(503, { detail: { reason: "graph_unavailable", message: "Grafo caído." } });

  await assert.rejects(client().estimate({ description: "x" }), ServiceUnavailableError);
});

test("httpStatusFor returns the right status for each taxonomy error", () => {
  assert.equal(httpStatusFor(new GuardrailError("x", { status: 400 })), 400);
  assert.equal(httpStatusFor(new UnauthorizedError("x", { status: 401 })), 401);
  assert.equal(httpStatusFor(new ConflictError("x", { status: 409 })), 409);
  assert.equal(httpStatusFor(new RateLimitedError("x", { status: 429 })), 429);
  assert.equal(httpStatusFor(new ServiceUnavailableError("x", { status: 503 })), 503);
  assert.equal(httpStatusFor(new UnavailableError("x")), 502);
  assert.equal(httpStatusFor(new Error("inesperado")), 500);
});
