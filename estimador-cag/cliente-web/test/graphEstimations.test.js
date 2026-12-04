import assert from "node:assert/strict";
import test from "node:test";

import request from "supertest";

import { createApp } from "../src/app.js";
import { GraphEstimationError } from "../src/graphEstimationClient.js";

const TRANSCRIPT = "x".repeat(120);

const STRUCTURE = {
  modules: [
    { name: "Backend", tasks: [{ name: "API", description: "Orders API" }] },
  ],
};

const ESTIMATE = {
  modules: [
    {
      name: "Backend",
      tasks: [
        {
          name: "API",
          description: "Orders API",
          estimated_hours: 12,
          reliability: 0.9,
          has_match: true,
        },
      ],
    },
  ],
  total_engineer_hours: 12,
  total_engineer_days: 2,
  grounded_task_ratio: 1,
  confidence: "high",
};

const ANALYSIS = {
  overall_confidence: "high",
  grounded_task_ratio: 1,
  weak_points: ["Only one analog."],
  summary: "Solid enough.",
};

function pausedStructure() {
  return {
    estimation_id: "est-1",
    state: "paused",
    complexity: "medium",
    pending_gate: {
      gate: "structure_review",
      estimation_id: "est-1",
      payload: { structure: STRUCTURE, complexity: "medium" },
    },
  };
}

function pausedAnalysis() {
  return {
    estimation_id: "est-1",
    state: "paused",
    pending_gate: {
      gate: "final_review",
      estimation_id: "est-1",
      payload: { estimate: ESTIMATE, analysis_report: ANALYSIS },
    },
  };
}

function completed(extra = {}) {
  return {
    estimation_id: "est-1",
    state: "completed",
    status: "validated",
    estimate: ESTIMATE,
    analysis_report: ANALYSIS,
    proposal: null,
    ...extra,
  };
}

function fakeClient(overrides = {}) {
  return {
    startStream: async () => ({ estimation_id: "est-1", state: "running" }),
    startRun: async () => pausedStructure(),
    resumeRunStream: async () => ({ estimation_id: "est-1", state: "running" }),
    getState: async () => pausedStructure(),
    getProgress: async () => ({ state: "running", activity: [] }),
    requestProposal: async () => ({ estimation_id: "est-1", title: "Propuesta" }),
    ...overrides,
  };
}

function makeApp(graphClient) {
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
    graphClient,
    agentProfiles: null,
    corpusIndex: null,
    corpusRuns: null,
  });
}

test("GET /graph-estimations/new renders the transcript form", async () => {
  const response = await request(makeApp(fakeClient())).get("/graph-estimations/new");
  assert.equal(response.status, 200);
  assert.match(response.text, /Grafo de estimación/);
});

test("POST /graph-estimations rejects a short transcript", async () => {
  const response = await request(makeApp(fakeClient()))
    .post("/graph-estimations")
    .type("form")
    .send({ transcript: "too short" });
  assert.equal(response.status, 422);
  assert.match(response.text, /al menos 100 caracteres/);
});

test("POST /graph-estimations starts the run streaming and opens the live panel", async () => {
  let received = "";
  const client = fakeClient({
    startStream: async (transcript) => {
      received = transcript;
      return { estimation_id: "est-1", state: "running" };
    },
  });
  const response = await request(makeApp(client))
    .post("/graph-estimations")
    .type("form")
    .send({ transcript: TRANSCRIPT });
  assert.equal(response.status, 302);
  assert.equal(response.headers.location, "/graph-estimations/est-1?live=1");
  assert.equal(received, TRANSCRIPT);
});

test("GET show?live=1 renders the Dragon Ball agents panel", async () => {
  const response = await request(makeApp(fakeClient())).get(
    "/graph-estimations/est-1?live=1",
  );
  assert.equal(response.status, 200);
  assert.match(response.text, /Los agentes están trabajando/);
  assert.match(response.text, /Maestro Roshi/);
  assert.match(response.text, /Shenron/);
});

test("GET show renders the live panel for a running run without ?live=1", async () => {
  const client = fakeClient({
    getState: async () => ({
      estimation_id: "est-1",
      state: "running",
      estimate: null,
      analysis_report: null,
      proposal: null,
      status: null,
    }),
    getProgress: async () => ({
      state: "running",
      activity: [
        { node: "classifier", label: "Clasificador", message: "Complejidad medium." },
      ],
    }),
  });
  const response = await request(makeApp(client)).get("/graph-estimations/est-1");
  assert.equal(response.status, 200);
  assert.match(response.text, /Los agentes están trabajando/);
  assert.match(response.text, /Maestro Roshi/);
});

test("GET show renders the structure gate for a paused run", async () => {
  const response = await request(makeApp(fakeClient())).get("/graph-estimations/est-1");
  assert.equal(response.status, 200);
  assert.match(response.text, /Gate 1/);
  assert.match(response.text, /Aprobar estructura/);
  assert.match(response.text, /Backend/);
  assert.match(response.text, /Orders API/);
});

test("GET show renders the estimate and the proposal action when completed", async () => {
  const client = fakeClient({ getState: async () => completed() });
  const response = await request(makeApp(client)).get("/graph-estimations/est-1");
  assert.equal(response.status, 200);
  assert.match(response.text, /Estimación/);
  assert.match(response.text, /12 h/);
  assert.match(response.text, /Días de ingeniero/);
  assert.match(response.text, /Informe de fiabilidad/);
  assert.match(response.text, /Generar propuesta comercial/);
});

test("GET show renders an existing proposal", async () => {
  const client = fakeClient({
    getState: async () => completed({ proposal: "# Propuesta comercial\nContenido." }),
  });
  const response = await request(makeApp(client)).get("/graph-estimations/est-1");
  assert.equal(response.status, 200);
  assert.match(response.text, /Propuesta comercial/);
});

test("POST resume maps the structure gate form to a decision", async () => {
  let received = null;
  const client = fakeClient({
    resumeRunStream: async (_id, decision) => {
      received = decision;
      return { estimation_id: "est-1", state: "running" };
    },
  });
  const response = await request(makeApp(client))
    .post("/graph-estimations/est-1/resume")
    .type("form")
    .send({ gate: "structure_review", approved: "1" });
  assert.equal(response.status, 302);
  assert.equal(response.headers.location, "/graph-estimations/est-1?live=1");
  assert.deepEqual(received, { approved: true });
});

test("POST resume maps the final gate form to a decision", async () => {
  let received = null;
  const client = fakeClient({
    resumeRunStream: async (_id, decision) => {
      received = decision;
      return { estimation_id: "est-1", state: "running" };
    },
  });
  const response = await request(makeApp(client))
    .post("/graph-estimations/est-1/resume")
    .type("form")
    .send({ gate: "final_review", validated: "1", want_proposal: "1" });
  assert.equal(response.status, 302);
  assert.deepEqual(received, { validated: true, want_proposal: true });
});

test("GET progress proxies the live activity feed", async () => {
  const client = fakeClient({
    getProgress: async () => ({
      state: "running",
      activity: [{ node: "classifier", label: "Clasificador", message: "Complejidad high." }],
    }),
  });
  const response = await request(makeApp(client)).get("/graph-estimations/est-1/progress");
  assert.equal(response.status, 200);
  assert.equal(response.body.activity[0].node, "classifier");
});

test("POST proposal requests the commercial proposal", async () => {
  let called = "";
  const client = fakeClient({
    requestProposal: async (id) => {
      called = id;
      return { estimation_id: id, title: "Propuesta" };
    },
  });
  const response = await request(makeApp(client))
    .post("/graph-estimations/est-1/proposal")
    .type("form")
    .send({});
  assert.equal(response.status, 302);
  assert.equal(called, "est-1");
});

test("a client error is shown on the form with its message", async () => {
  const client = fakeClient({
    startStream: async () => {
      throw new GraphEstimationError("El grafo no está disponible.", { status: 503 });
    },
  });
  const response = await request(makeApp(client))
    .post("/graph-estimations")
    .type("form")
    .send({ transcript: TRANSCRIPT });
  assert.equal(response.status, 503);
  assert.match(response.text, /no está disponible/);
});
