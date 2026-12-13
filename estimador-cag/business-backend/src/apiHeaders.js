// Cabeceras comunes de toda llamada al servicio IA. El token de servicio es la
// capa 1 (quiénes somos); cada router añade su X-API-Key (capa 2) encima.
export function buildApiHeaders({ serviceToken = "", extra = {} } = {}) {
  return {
    "Content-Type": "application/json",
    ...(serviceToken ? { "X-Service-Token": serviceToken } : {}),
    ...extra,
  };
}
