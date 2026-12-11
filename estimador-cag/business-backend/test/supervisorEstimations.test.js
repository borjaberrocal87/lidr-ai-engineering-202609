import assert from "node:assert/strict";
import test from "node:test";

import request from "supertest";

import { createApp } from "../src/app.js";
import { SupervisorEstimationError } from "../src/supervisorEstimationClient.js";

const TRANSCRIPT = "x".repeat(120);

const ESTIMATE = {
  components: [
    { name: "Authentication", estimated_hours: 12, unbudgeted: false, reference_budget_ids: ["B1"], rationale: "Median." },
  ],
  total_hours: 12,
};

function paused() {
  return {
    estimation_id: "est-1",
    state: "paused",
    status: "awaiting_human_review",
    confidence: 0.1,
    pending_review: {
      gate: "low_confidence_review",
      estimation_id: "est-1",
      reasons: ["confidence 0.10 is below the 0.60 threshold"],
      confidence: 0.1,
      threshold: 0.6,
      estimate: ESTIMATE,
    },
    estimate: ESTIMATE,
    requirements: ["authentication backend"],
    components: [{ name: "Authentication", category: "backend" }],
    budget_matches: [],
    validation: { ok: false, issues: ["no historical reference"] },
    routing_history: [
      { step: 1, next_agent: "requirements_extractor", source: "fallback", reason: "need components" },
    ],
    agent_contributions: [
      {
        step: 1,
        agent: "requirements_extractor",
        action: "extract_requirements",
        tool: null,
        outcome: "ok",
        duration_ms: 5,
        summary: "1 requirement",
      },
    ],
  };
}

function completed() {
  return {
    estimation_id: "est-1",
    state: "completed",
    status: "validated",
    confidence: 0.95,
    estimate: ESTIMATE,
    requirements: ["authentication backend"],
    components: [{ name: "Authentication", category: "backend" }],
    budget_matches: [],
    validation: { ok: true, issues: [] },
    routing_history: [
      { step: 1, next_agent: "human_review_gate", source: "llm", reason: "done" },
    ],
    agent_contributions: [],
    human_decision: { decision: "approve" },
  };
}

function fakeClient(overrides = {}) {
  return {
    startRun: async () => paused(),
    resumeRun: async () => completed(),
    getState: async () => paused(),
    ...overrides,
  };
}

function makeApp(supervisorClient) {
  return createApp({
    repo: null,
    estimator: null,
    ingestion: null,
    chunkingRepo: null,
    embeddings: null,
    config: null,
    ragEstimations: null,
    ragClient: null,
    agentClient: null,
    graphClient: null,
    supervisorClient,
    agentProfiles: null,
    corpusIndex: null,
    corpusRuns: null,
  });
}

test("GET /supervisor-estimations/new renders the transcript form", async () => {
  const response = await request(makeApp(fakeClient())).get("/supervisor-estimations/new");
  assert.equal(response.status, 200);
  assert.match(response.text, /Flujo supervisor/);
});

test("POST /supervisor-estimations rejects a short transcript", async () => {
  const response = await request(makeApp(fakeClient()))
    .post("/supervisor-estimations")
    .type("form")
    .send({ transcript: "too short" });
  assert.equal(response.status, 422);
  assert.match(response.text, /al menos 100 caracteres/);
});

test("POST /supervisor-estimations renders the human review inbox when paused", async () => {
  const response = await request(makeApp(fakeClient()))
    .post("/supervisor-estimations")
    .type("form")
    .send({ transcript: TRANSCRIPT });
  assert.equal(response.status, 200);
  assert.match(response.text, /Revisión humana/);
  assert.match(response.text, /below the 0.60 threshold/);
  assert.match(response.text, /Aprobar estimación/);
  assert.match(response.text, /Rechazar/);
});

test("POST /supervisor-estimations renders the estimate when completed", async () => {
  const client = fakeClient({ startRun: async () => completed() });
  const response = await request(makeApp(client))
    .post("/supervisor-estimations")
    .type("form")
    .send({ transcript: TRANSCRIPT });
  assert.equal(response.status, 200);
  assert.match(response.text, /completada/);
  assert.match(response.text, /Enrutado del supervisor/);
  assert.match(response.text, /12 h/);
});

test("POST resume maps the form to the decision and renders the result", async () => {
  let received = null;
  const client = fakeClient({
    resumeRun: async (_id, payload) => {
      received = payload;
      return completed();
    },
  });
  const response = await request(makeApp(client))
    .post("/supervisor-estimations/est-1/resume")
    .type("form")
    .send({ decision: "adjust", overrides_json: '{"total_hours": 14}' });

  assert.equal(response.status, 200);
  assert.deepEqual(received, { decision: "adjust", estimate_overrides: { total_hours: 14 } });
});

test("GET show renders the pending review from the state endpoint", async () => {
  const response = await request(makeApp(fakeClient())).get(
    "/supervisor-estimations/est-1",
  );
  assert.equal(response.status, 200);
  assert.match(response.text, /esperando revisión/);
});

test("a client error is shown on the form with its message", async () => {
  const client = fakeClient({
    startRun: async () => {
      throw new SupervisorEstimationError("El flujo no está disponible.", { status: 503 });
    },
  });
  const response = await request(makeApp(client))
    .post("/supervisor-estimations")
    .type("form")
    .send({ transcript: TRANSCRIPT });
  assert.equal(response.status, 503);
  assert.match(response.text, /no está disponible/);
});
