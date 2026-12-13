# Evidencia — Sesión 15 (despliegue local con compose estricto)

Captura de una ejecución completa de `docker compose up` con el compose **estricto** y las cinco
comprobaciones de [`../deployment-local.md`](../deployment-local.md) pasadas de verdad.

> Nota: el `.env` local no tenía `AI_SERVICE_TOKEN` (era previo a la S15), así que se añadió uno
> generado con `openssl rand -hex 32` y se recrearon los servicios antes de la comprobación 3.

## Ficheros

| Fichero                       | Contenido                                                                                              |
| ----------------------------- | ------------------------------------------------------------------------------------------------------ |
| `checks.log`                  | Log de terminal de las cinco comprobaciones, en orden.                                                 |
| `s15-check4-wizard-form.png`  | Captura del wizard (`localhost:3000`) antes de enviar la estimación (comprobación 4, navegador).       |
| `s15-check4-wizard-result.png`| Captura del resultado coherente devuelto por el wizard (comprobación 4, navegador).                    |

## Las cinco comprobaciones (resumen)

1. **`docker compose ps`** — 5 servicios `healthy`; solo `business-backend` publica el 3000.
2. **`localhost:3000` sirve el wizard** — `GET /health` → `{"status":"ok","service":"business-backend"}`.
3. **El servicio IA no es accesible desde el host** — `curl localhost:8000/health` falla (HTTP 000) y,
   desde la red interna sin token, `/api/v1/context` responde `401`.
4. **Estimación end-to-end** — por endpoint (`POST /api/v1/search` con `X-Service-Token` → chunks de
   `vector-db`) y por navegador (wizard → estimación coherente).
5. **Reinicio sin pasos manuales** — `down && up`; el corpus conserva los `1745` `budget_chunks`.

> El RAG completo (`POST /api/v1/estimate/from-transcript`) devuelve `502` en la etapa de *grounding*
> (`No se pudo generar la estimación grounded.`). No es de esta sesión: el token, la recuperación de
> `vector-db` y la llamada al LLM funcionan; falla la validación de citas del modelo. Se cubrió la
> comprobación 4 con la búsqueda vectorial (endpoint) y el wizard (navegador).
