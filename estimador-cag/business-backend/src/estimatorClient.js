import { buildApiHeaders } from "./apiHeaders.js";
import {
  ConfigError,
  EstimatorError,
  GuardrailError,
  InputError,
  ProviderError,
  UnavailableError,
  mapHttpError,
} from "./estimatorErrors.js";

// Re-exportamos la taxonomía para no romper los imports existentes que todavía
// la referencian desde aquí (``from "./estimatorClient.js"``). La fuente de
// verdad es ``estimatorErrors.js``.
export {
  ConfigError,
  EstimatorError,
  GuardrailError,
  InputError,
  ProviderError,
  UnavailableError,
  ConflictError,
  RateLimitedError,
  ServiceUnavailableError,
  UnauthorizedError,
  httpStatusFor,
} from "./estimatorErrors.js";

export class HttpEstimatorClient {
  constructor({ baseUrl, timeoutMs = 60000, serviceToken = "" }) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.timeoutMs = timeoutMs;
    this.serviceToken = serviceToken;
  }

  async #request(path, { method = "GET", body } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      return await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: buildApiHeaders({ serviceToken: this.serviceToken }),
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
    } catch (error) {
      throw new UnavailableError(`No se pudo contactar con la API en ${this.baseUrl}.`, {
        reason: error.name,
      });
    } finally {
      clearTimeout(timer);
    }
  }

  async getContext(promptVersion) {
    const query = promptVersion ? `?prompt_version=${encodeURIComponent(promptVersion)}` : "";
    const response = await this.#request(`/api/v1/context${query}`);
    if (!response.ok) {
      // Antes cualquier no-OK se reportaba como ProviderError: un 401 o un 429
      // acababan como 502. Ahora el mapeo distingue la causa real.
      throw await mapHttpError(response, {
        fallbackMessage: "No se pudo cargar el contexto de la API.",
      });
    }
    return response.json();
  }

  async estimate(payload, { promptVersion } = {}) {
    const query = promptVersion ? `?prompt_version=${encodeURIComponent(promptVersion)}` : "";
    const response = await this.#request(`/api/v1/estimate${query}`, {
      method: "POST",
      body: payload,
    });

    if (response.ok) {
      return response.json();
    }

    throw await mapHttpError(response);
  }
}
