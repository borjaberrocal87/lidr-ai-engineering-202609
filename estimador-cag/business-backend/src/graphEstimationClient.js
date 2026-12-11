import { buildApiHeaders } from "./apiHeaders.js";
import { EstimatorError, UnavailableError } from "./estimatorClient.js";

export class GraphEstimationError extends EstimatorError {}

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
 * Cliente del grafo de estimación multi-agente (Sesión 13).
 *
 * El flujo se vertebra sobre un ``estimation_id`` (= thread_id del checkpointer):
 * arranca y pausa en el gate 1, se reanuda con la decisión humana, y expone el
 * estado/actividad para el panel en vivo. La propuesta comercial se pide aparte
 * sobre la estimación ya validada.
 */
export class HttpGraphEstimationClient {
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
      throw new GraphEstimationError(message || `Error ${response.status} del servicio IA.`, {
        status: response.status,
      });
    }
    return response.json();
  }

  /** Arranca el flujo y devuelve el estado pausado en el primer gate. */
  async startRun(transcript, estimationId = null) {
    const body = { transcript };
    if (estimationId) body.estimation_id = estimationId;
    return this.#request("POST", "/api/v1/graph/estimate/from-transcript", body);
  }

  /**
   * Arranca el flujo en segundo plano (streaming de actividad).
   *
   * Devuelve de inmediato ``{estimation_id, state: "running"}``: el panel en vivo
   * hace polling de ``getProgress`` hasta que la ejecución pausa o termina.
   */
  async startStream(transcript, estimationId = null) {
    const body = { transcript };
    if (estimationId) body.estimation_id = estimationId;
    return this.#request("POST", "/api/v1/graph/estimate/stream", body);
  }

  /** Reanuda con la decisión humana (bloqueante hasta el siguiente gate). */
  async resumeRun(estimationId, decision) {
    return this.#request("POST", `/api/v1/graph/estimate/${estimationId}/resume`, {
      decision,
    });
  }

  /** Reanuda en segundo plano (streaming de actividad). */
  async resumeRunStream(estimationId, decision) {
    return this.#request("POST", `/api/v1/graph/estimate/${estimationId}/resume-stream`, {
      decision,
    });
  }

  /** Snapshot actual de la ejecución (gate pendiente + artefactos). */
  async getState(estimationId) {
    return this.#request("GET", `/api/v1/graph/estimate/${estimationId}/state`);
  }

  /** Estado + feed de actividad de una ejecución en curso. */
  async getProgress(estimationId) {
    return this.#request("GET", `/api/v1/graph/estimate/${estimationId}/progress`);
  }

  /** Redacta la propuesta comercial sobre la estimación validada. */
  async requestProposal(estimationId) {
    return this.#request("POST", `/api/v1/graph/estimate/${estimationId}/proposal`);
  }

  /** Alias histórico: el wizard antiguo llamaba así al arranque. */
  async estimateFromTranscript(transcript, estimationId = null) {
    return this.startRun(transcript, estimationId);
  }
}
