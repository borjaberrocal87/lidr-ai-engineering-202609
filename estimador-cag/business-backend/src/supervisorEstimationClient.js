import { buildApiHeaders } from "./apiHeaders.js";
import { EstimatorError, UnavailableError } from "./estimatorClient.js";

export class SupervisorEstimationError extends EstimatorError {}

async function readDetail(response) {
  try {
    const payload = await response.json();
    const detail = payload?.detail ?? payload;
    if (detail && typeof detail === "object") {
      return { message: detail.message || "" };
    }
    return { message: String(detail ?? "") };
  } catch {
    return { message: response.statusText };
  }
}

/**
 * Cliente del flujo supervisor multi-agente (Sesión 14).
 *
 * Un ``estimation_id`` (= thread_id del checkpointer, con namespace ``s14:``)
 * vertebra tres verbos: arrancar (puede terminar o pausar para revisión humana),
 * reanudar con la decisión del revisor y leer el snapshot de una pausa antigua.
 */
export class HttpSupervisorEstimationClient {
  constructor({ baseUrl, timeoutMs = 300000, estimateApiKey = "", serviceToken = "" }) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.timeoutMs = timeoutMs;
    this.estimateApiKey = estimateApiKey;
    this.serviceToken = serviceToken;
  }

  #headers() {
    return buildApiHeaders({
      serviceToken: this.serviceToken,
      extra: this.estimateApiKey ? { "X-API-Key": this.estimateApiKey } : {},
    });
  }

  async #request(method, path, body = null) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    let response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: this.#headers(),
        body: body === null ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch (error) {
      throw new UnavailableError(`No se pudo contactar con el servicio IA en ${this.baseUrl}.`, {
        reason: error.name,
      });
    } finally {
      clearTimeout(timer);
    }

    if (!response.ok) {
      const { message } = await readDetail(response);
      throw new SupervisorEstimationError(message || `Error ${response.status} del servicio IA.`, {
        status: response.status,
      });
    }
    return response.json();
  }

  /** Arranca el flujo; devuelve la estimación o una revisión humana pendiente. */
  async startRun(transcript, estimationId = null) {
    const body = { transcript };
    if (estimationId) body.estimation_id = estimationId;
    return this.#request("POST", "/api/v1/supervisor/estimate/from-transcript", body);
  }

  /** Reanuda una pausa con la decisión del revisor. */
  async resumeRun(estimationId, { decision, estimate_overrides = null, note = null } = {}) {
    const body = { decision };
    if (estimate_overrides) body.estimate_overrides = estimate_overrides;
    if (note) body.note = note;
    return this.#request(
      "POST",
      `/api/v1/supervisor/estimations/${estimationId}/resume`,
      body,
    );
  }

  /** Snapshot actual de la ejecución (pausa pendiente + artefactos). */
  async getState(estimationId) {
    return this.#request("GET", `/api/v1/supervisor/estimations/${estimationId}/state`);
  }
}
