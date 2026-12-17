import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import express from "express";

import { DETAIL_LEVELS, OUTPUT_FORMATS, PROJECT_TYPES, humanize } from "./constants.js";
import { httpStatusFor } from "./estimatorErrors.js";
import { agentEstimationsRouter } from "./routes/agentEstimations.js";
import { agentProfilesRouter } from "./routes/agentProfiles.js";
import { aiSettingsRouter } from "./routes/aiSettings.js";
import { chunkingLabRouter } from "./routes/chunkingLab.js";
import { corpusIndexRouter } from "./routes/corpusIndex.js";
import { estimationsRouter } from "./routes/estimations.js";
import { graphEstimationsRouter } from "./routes/graphEstimations.js";
import { ingestionRouter } from "./routes/ingestion.js";
import { ragEstimationsRouter } from "./routes/ragEstimations.js";
import { supervisorEstimationsRouter } from "./routes/supervisorEstimations.js";

const here = dirname(fileURLToPath(import.meta.url));

export function createApp({
  repo,
  estimator,
  ingestion,
  chunkingRepo,
  embeddings,
  config,
  ragEstimations,
  ragClient,
  agentClient,
  graphClient,
  supervisorClient,
  agentProfiles,
  corpusIndex,
  corpusRuns,
}) {
  const app = express();

  app.set("view engine", "ejs");
  app.set("views", join(here, "..", "views"));
  // `extended: true` permite editar módulos/tareas anidados del wizard RAG
  // (modules[0][tasks][1][name]). Los formularios antiguos no se ven afectados.
  // `limit` deja sitio al avatar de un perfil (data URL de hasta 512 KB).
  app.use(express.urlencoded({ extended: true, limit: "1mb" }));
  app.use(express.static(join(here, "..", "public")));

  app.locals.humanize = humanize;
  app.locals.projectTypes = PROJECT_TYPES;
  app.locals.detailLevels = DETAIL_LEVELS;
  app.locals.outputFormats = OUTPUT_FORMATS;
  app.locals.formatDate = (value) =>
    new Date(value).toISOString().slice(0, 16).replace("T", " ");
  app.locals.year = new Date().getFullYear();

  app.get("/health", (req, res) => res.json({ status: "ok", service: "business-backend" }));

  app.use(async (req, res, next) => {
    res.locals.primaryModel = config ? await config.getPrimaryModel() : null;
    next();
  });

  app.use(estimationsRouter({ repo, estimator }));
  app.use(ingestionRouter({ ingestion }));
  if (chunkingRepo && embeddings) {
    app.use(chunkingLabRouter({ chunkingRepo, embeddings }));
  }
  if (config) {
    app.use(aiSettingsRouter({ config }));
  }
  if (ragEstimations && ragClient) {
    app.use(ragEstimationsRouter({ ragEstimations, ragClient, agentClient, agentProfiles }));
  }
  if (corpusIndex && corpusRuns) {
    app.use(corpusIndexRouter({ corpusIndex, corpusRuns }));
  }
  if (agentClient) {
    app.use(agentEstimationsRouter({ agentClient }));
  }
  if (graphClient) {
    app.use(graphEstimationsRouter({ graphClient }));
  }
  if (supervisorClient) {
    app.use(supervisorEstimationsRouter({ supervisorClient }));
  }
  if (agentProfiles) {
    app.use(agentProfilesRouter({ agentProfiles }));
  }

  app.use((req, res) => res.status(404).render("not-found"));
  // eslint-disable-next-line no-unused-vars
  app.use((err, req, res, next) => {
    // Sesión 15 — red de seguridad. Si el error es de la taxonomía del servicio
    // IA, se responde con su código real (401, 429, 409, 502, 503…) en lugar de
    // enmascararlo como un 500 genérico.
    const status = httpStatusFor(err);
    if (status >= 400 && status < 500) {
      res.status(status).render("error", {
        message: err.message || "No autorizado.",
      });
      return;
    }
    console.error("Unhandled error:", err);
    res.status(500).render("error", { message: "Se produjo un error inesperado." });
  });

  return app;
}
