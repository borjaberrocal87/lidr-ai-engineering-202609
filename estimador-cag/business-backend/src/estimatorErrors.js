// Taxonomía de errores compartida del servicio IA (Sesión 15).
//
// Un solo punto de verdad para los códigos HTTP que devuelve el servicio IA y
// las excepciones que el backend de negocio levanta ante cada uno. Antes cada
// cliente duplicaba el mapeo status -> excepción; ahora todos importan de aquí.
//
// La clave del diseño: los códigos de error del proveedor LLM y los de
// disponibilidad están separados a propósito.
//
//   502 ProviderError            el LLM falló (pipeline roto, upstream 5xx)
//   503 ConfigError              el proveedor no está configurado
//   503 ServiceUnavailableError  una dependencia (vector-db, Redis) está caída
//
// Un 401 ya no se convierte en un 500: el router lo rescata y muestra una página
// de "no autorizado" en lugar de reventar.

export class EstimatorError extends Error {
  constructor(message, { status = 0, reason = "" } = {}) {
    super(message);
    this.name = this.constructor.name;
    this.status = status;
    this.reason = reason;
  }
}

// 400 — entrada rechazada por los guardrails.
export class GuardrailError extends EstimatorError {}
// 422 — la petición no supera la validación del modelo.
export class InputError extends EstimatorError {}
// 401/403 — token de servicio o API key inválidos/ausentes.
export class UnauthorizedError extends EstimatorError {}
// 429 — rate limit (slowapi); el usuario debe reintentar más tarde.
export class RateLimitedError extends EstimatorError {}
// 409 — conflicto de estado (p. ej. reanudar un grafo sin gate pendiente).
export class ConflictError extends EstimatorError {}
// 503 — el proveedor LLM no está configurado.
export class ConfigError extends EstimatorError {}
// 503 — una dependencia del servicio (vector-db, Redis) está caída.
export class ServiceUnavailableError extends EstimatorError {}
// 502 — el proveedor LLM falló (upstream 5xx, pipeline roto).
export class ProviderError extends EstimatorError {}
// Sin status — no se pudo contactar con la API (timeout, conexión rechazada).
export class UnavailableError extends EstimatorError {}

export async function readDetail(response) {
  try {
    const payload = await response.json();
    const detail = payload?.detail ?? payload;
    if (detail && typeof detail === "object") {
      return { message: detail.message || "", reason: detail.reason || "" };
    }
    return { message: String(detail ?? ""), reason: "" };
  } catch {
    return { message: response.statusText, reason: "" };
  }
}

const STATUS_CTORS = {
  400: GuardrailError,
  401: UnauthorizedError,
  403: UnauthorizedError,
  409: ConflictError,
  422: InputError,
  429: RateLimitedError,
  502: ProviderError,
};

// 503 es ambiguo a propósito: puede ser "proveedor no configurado" o
// "dependencia caída". Si la respuesta trae `reason` lo usamos para distinguir;
// en caso contrario asumimos el caso histórico (proveedor no configurado).
const SERVICE_UNAVAILABLE_REASONS = new Set([
  "dependency_unavailable",
  "vector_db_unavailable",
  "graph_unavailable",
  "not_ready",
]);

// Código HTTP con el que un router debe responder ante cada error conocido.
// Evita que un 401/429/409 del servicio IA se convierta en un 500 en el backend.
const ERROR_STATUS = {
  GuardrailError: 400,
  UnauthorizedError: 401,
  ConflictError: 409,
  InputError: 422,
  RateLimitedError: 429,
  ConfigError: 502,
  ProviderError: 502,
  ServiceUnavailableError: 503,
  UnavailableError: 502,
};

export function httpStatusFor(error) {
  if (typeof error?.status === "number" && error.status >= 400 && error.status < 600) {
    return error.status;
  }
  const byName = ERROR_STATUS[error?.constructor?.name];
  return byName ?? 500;
}

export async function mapHttpError(response, { fallbackMessage = "" } = {}) {
  const { message, reason } = await readDetail(response);
  const status = response.status;

  if (status === 503) {
    const Ctor = SERVICE_UNAVAILABLE_REASONS.has(reason)
      ? ServiceUnavailableError
      : ConfigError;
    return new Ctor(
      message || fallbackMessage || "El servicio IA no está disponible.",
      { status, reason },
    );
  }

  const Ctor = STATUS_CTORS[status];
  if (Ctor) {
    return new Ctor(
      message || fallbackMessage || `Error ${status} del servicio IA.`,
      { status, reason },
    );
  }

  return new EstimatorError(
    message || fallbackMessage || `Error ${status} del servicio IA.`,
    { status, reason },
  );
}
