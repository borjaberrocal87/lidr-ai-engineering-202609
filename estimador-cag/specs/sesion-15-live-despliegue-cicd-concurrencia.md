# Spec — Proyecto 9 (en directo): despliegue EC2, CI/CD y hallazgos de concurrencia (Sesión 15)

## Objetivo

La parte previa de la sesión dejó el sistema **reproducible y desplegable** en local: compose estricto,
red interna y token de servicio. Esta parte (en directo) cierra el círculo que la PaaS hacía por nosotros:
**construir las imágenes en CI, publicarlas en GHCR y desplegarlas en una instancia con TLS y reinicio
automático**, más un diagnóstico honesto de los límites de concurrencia reales del sistema.

## Entregables

1. **Sondas de salud separadas** — `/health` (liveness puro, no toca nada) y `/health/ready` (readiness:
   vector-db + Redis, nunca el LLM; 503 cuando cae una dependencia). Ver `app/api/health.py`.
2. **Taxonomía de errores del cliente Node** — `401/403 → UnauthorizedError`, `409 → ConflictError`,
   `429 → RateLimitedError`, `503` diferenciado por `reason`; el handler global responde con el código real
   en vez de un 500. Ver `business-backend/src/estimatorErrors.js`.
3. **Contrato de servicios** — `docs/contract/business-backend-consumed-routes.json` (36 rutas) + el
   verificador `ai-service/scripts/check_contract.py` y su job de CI.
4. **Compose de producción + infraestructura** — `docker-compose.prod.yml` (Caddy única frontera pública,
   `ports: !reset []`), `deploy/{Caddyfile,bootstrap.sh,estimator.service}` y
   `scripts/{dump_corpus,restore_corpus}.sh`.
5. **CI/CD** — jobs `build` (GHCR, por SHA) y `deploy` (gateado por `CD_ENABLED`) en `.github/workflows/ci.yml`.
6. **Fixtures de modos de fallo** — `ai-service/exercises/session-15/failure_modes/` + el test que fija las
   dos mitades de cada lección.
7. **Docs de límites reales** — `docs/scalability-estimador.md` (5 ops de LLM concurrentes, 1 worker), junto
   a `docs/ci-cd.md` y `docs/deploy-ec2.md`.

## Hallazgo central

El servicio IA atiende **5 operaciones de LLM simultáneas** en una instancia de 1-2 vCPU, y no está escrito
en ninguna configuración: es el tamaño del executor por defecto de `asyncio.to_thread` (`min(32, cpu+4)`)
con `uvicorn` a un solo worker. El backend Node no repite el cuello de "3 hilos Puma" de Rails (`fetch` es
no bloqueante), pero encola conexiones largas (hasta 600 s) contra esos 5 hilos. Nada de esto se implementa
aquí: se documenta con fichero y línea para saber qué se rompería primero.

## Criterios de "hecho"

- [x] `/health/ready` responde 200 con dependencias y 503 con alguna caída, sin llamar al LLM
- [x] El cliente Node mapea 401/409/429 y deja de enmascarar todo como 502/500
- [x] `scripts/check_contract.py` pasa sobre las 36 rutas
- [x] `docker-compose.prod.yml` publica solo Caddy; `deploy/` y `scripts/` versionados
- [x] CI con jobs `contract`, `build` y `deploy` (este último gateado)
- [x] Fixtures + test de failure modes en verde
- [x] Docs de escalabilidad, CI/CD y despliegue escritos con datos propios
