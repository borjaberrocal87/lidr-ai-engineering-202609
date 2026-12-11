import { Router } from "express";

import { GraphEstimationError } from "../graphEstimationClient.js";
import { UnavailableError } from "../estimatorClient.js";

const MIN_TRANSCRIPT = 100;

function parseJsonField(raw) {
  const text = String(raw || "").trim();
  if (!text) return null;
  return JSON.parse(text);
}

/** Traduce el formulario del gate a la decisión que espera el servicio IA. */
function decisionFromBody(body) {
  if (body.gate === "structure_review") {
    const decision = { approved: body.approved === "1" };
    try {
      const modules = parseJsonField(body.modules_json);
      if (modules) decision.modules = modules;
    } catch {
      delete decision.modules;
    }
    return decision;
  }
  if (body.gate === "final_review") {
    const decision = {
      validated: body.validated === "1",
      want_proposal: body.want_proposal === "1",
    };
    try {
      const overrides = parseJsonField(body.overrides_json);
      if (overrides) decision.estimate_overrides = overrides;
    } catch {
      delete decision.estimate_overrides;
    }
    return decision;
  }
  return {};
}

function errorStatus(error) {
  return error.status === 502 || error.status === 503 ? error.status : 400;
}

export function graphEstimationsRouter({ graphClient }) {
  const router = Router();

  router.get("/graph-estimations/new", (req, res) => {
    res.render("graph-estimations/new", { values: {}, error: "" });
  });

  router.post("/graph-estimations", async (req, res, next) => {
    const transcript = String(req.body.transcript || "").trim();
    if (transcript.length < MIN_TRANSCRIPT) {
      res.status(422).render("graph-estimations/new", {
        values: { transcript },
        error: `La transcripción debe tener al menos ${MIN_TRANSCRIPT} caracteres.`,
      });
      return;
    }

    try {
      // Arranque en segundo plano: el wizard muestra el panel de agentes desde
      // el primer nodo y hace polling hasta el gate 1.
      const run = await graphClient.startStream(transcript);
      res.redirect(`/graph-estimations/${run.estimation_id}?live=1`);
    } catch (error) {
      if (error instanceof GraphEstimationError || error instanceof UnavailableError) {
        res.status(errorStatus(error)).render("graph-estimations/new", {
          values: { transcript },
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.get("/graph-estimations/:id", async (req, res, next) => {
    try {
      const run = await graphClient.getState(req.params.id);
      let progress = null;
      if (req.query.live === "1" || run.state === "running") {
        progress = await graphClient.getProgress(req.params.id).catch(() => null);
      }
      res.render("graph-estimations/show", {
        run,
        progress,
        live: req.query.live === "1" || run.state === "running",
        error: "",
      });
    } catch (error) {
      if (error instanceof GraphEstimationError || error instanceof UnavailableError) {
        res.status(errorStatus(error)).render("graph-estimations/new", {
          values: {},
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.post("/graph-estimations/:id/resume", async (req, res, next) => {
    try {
      await graphClient.resumeRunStream(req.params.id, decisionFromBody(req.body));
      res.redirect(`/graph-estimations/${req.params.id}?live=1`);
    } catch (error) {
      if (error instanceof GraphEstimationError || error instanceof UnavailableError) {
        const status = errorStatus(error);
        res.status(status).render("graph-estimations/new", {
          values: {},
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.post("/graph-estimations/:id/proposal", async (req, res, next) => {
    try {
      await graphClient.requestProposal(req.params.id);
      res.redirect(`/graph-estimations/${req.params.id}`);
    } catch (error) {
      if (error instanceof GraphEstimationError || error instanceof UnavailableError) {
        const status = errorStatus(error);
        res.status(status).render("graph-estimations/new", {
          values: {},
          error: error.message,
        });
        return;
      }
      next(error);
    }
  });

  router.get("/graph-estimations/:id/progress", async (req, res) => {
    try {
      const progress = await graphClient.getProgress(req.params.id);
      res.json(progress);
    } catch (error) {
      const status = errorStatus(error);
      res.status(status).json({ error: error.message });
    }
  });

  return router;
}
