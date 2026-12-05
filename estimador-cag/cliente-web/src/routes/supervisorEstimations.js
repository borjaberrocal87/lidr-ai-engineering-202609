import { Router } from "express";

import { SupervisorEstimationError } from "../supervisorEstimationClient.js";
import { UnavailableError } from "../estimatorClient.js";

const MIN_TRANSCRIPT = 100;

function parseJsonField(raw) {
  const text = String(raw || "").trim();
  if (!text) return null;
  return JSON.parse(text);
}

function decisionFromBody(body) {
  const decision =
    body.decision === "reject" || body.decision === "adjust" ? body.decision : "approve";
  const payload = { decision };
  try {
    const overrides = parseJsonField(body.overrides_json);
    if (overrides) payload.estimate_overrides = overrides;
  } catch {
    // Un JSON inválido se ignora: la decisión sigue siendo válida sin overrides.
  }
  return payload;
}

function errorStatus(error) {
  return error.status === 502 || error.status === 503 ? error.status : 400;
}

export function supervisorEstimationsRouter({ supervisorClient }) {
  const router = Router();

  router.get("/supervisor-estimations/new", (req, res) => {
    res.render("supervisor-estimations/new", { values: {}, error: "" });
  });

  router.post("/supervisor-estimations", async (req, res, next) => {
    const transcript = String(req.body.transcript || "").trim();
    if (transcript.length < MIN_TRANSCRIPT) {
      res.status(422).render("supervisor-estimations/new", {
        values: { transcript },
        error: `La transcripción debe tener al menos ${MIN_TRANSCRIPT} caracteres.`,
      });
      return;
    }

    try {
      const run = await supervisorClient.startRun(transcript);
      res.status(200).render("supervisor-estimations/show", { run, error: "" });
    } catch (error) {
      if (error instanceof SupervisorEstimationError || error instanceof UnavailableError) {
        res.status(errorStatus(error)).render("supervisor-estimations/new", {
          values: { transcript },
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.get("/supervisor-estimations/:id", async (req, res, next) => {
    try {
      const run = await supervisorClient.getState(req.params.id);
      res.render("supervisor-estimations/show", { run, error: "" });
    } catch (error) {
      if (error instanceof SupervisorEstimationError || error instanceof UnavailableError) {
        res.status(errorStatus(error)).render("supervisor-estimations/new", {
          values: {},
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.post("/supervisor-estimations/:id/resume", async (req, res, next) => {
    try {
      const run = await supervisorClient.resumeRun(
        req.params.id,
        decisionFromBody(req.body),
      );
      res.status(200).render("supervisor-estimations/show", { run, error: "" });
    } catch (error) {
      if (error instanceof SupervisorEstimationError || error instanceof UnavailableError) {
        const status = errorStatus(error);
        res.status(status).render("supervisor-estimations/new", {
          values: {},
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  return router;
}
