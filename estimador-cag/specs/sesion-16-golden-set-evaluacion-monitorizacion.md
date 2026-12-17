# Spec — Proyecto 9: Golden set, evaluation harness y monitorización del sistema en producción (Sesión 16)

## Objetivo

Tras la Sesión 15 el sistema está **desplegado y reproducible**: compose estricto con frontera de red,
token de servicio, CI/CD con imágenes en GHCR y despliegue EC2 con Caddy. El smoke test confirma que
responde. Pero responde **a ciegas**: no sabéis si estima con acierto, si el último cambio de prompt degradó
la calidad, ni cuánto cuesta cada respuesta. El healthcheck dice que el proceso vive; no dice que el
sistema *estime bien*.

Esta sesión pone al sistema bajo medición con tres piezas:

1. **Un golden test set** (`ai-service/eval/golden_set.json`): ≥5 transcripciones de referencia con su
   estimación esperada y rango aceptable — incluyendo al menos un **caso de abstención**, donde la
   respuesta correcta no es un número sino reconocer que no hay datos suficientes. Sin él, "el sistema
   estima bien" es una opinión; con él, es un número.
2. **Un evaluation harness** (`ai-service/eval/run_eval.py`): lanza el set contra el **servicio IA
   desplegado** — modelo real, no mock — compara cada respuesta con lo esperado y agrega métricas
   (`within_range_rate`, `mean_absolute_error`, `abstention_correct`, `mean_latency_ms`). Cada ejecución
   queda versionada en `ai-service/eval/reports/`: esa serie temporal es la que permite detectar que un
   cambio ha degradado la calidad.
3. **Un dashboard básico de monitorización** (`ai-service/eval/dashboard.py`): latencia (media y p95),
   coste por petición (derivado de tokens) y tasa de error, leídos de las señales que el servicio IA
   empieza a emitir por petición. El golden set mide la calidad *cuando vosotros lanzáis la evaluación*;
   el dashboard mide lo que pasa en producción *todo el rato*. Prueba de laboratorio y monitor de
   constantes vitales.

La distinción que gobierna toda la sesión: **evaluar no es testear**. En CI el modelo se mockea porque CI
testea *vuestro código* (perfil `test` del compose, S15); este ejercicio evalúa *el modelo*, así que llama
al modelo de verdad, gasta tokens y corre de forma **deliberada** contra el sistema desplegado — nunca en
cada commit.

Al terminar tendrás:

- `ai-service/eval/golden_set.json` con 6 casos (5 de estimación + 1 de abstención), en inglés — la lengua
  del corpus que alimenta la recuperación — y con los valores esperados **derivados de las estadísticas
  reales del corpus**, no a ojo.
- `ai-service/eval/run_eval.py`: harness ejecutable con auth de dos capas (S15 + S9) por variable de
  entorno, autolimitado por debajo del rate limit del endpoint, y con una trampa esquivada a propósito —
  **no envía `idempotency_key`**, porque enviarla mediría la caché idempotente (S9) en vez del modelo.
- `ai-service/eval/reports/`: una ejecución de ejemplo del harness + `dashboard.html` / `dashboard.json`
  generados, más la captura del panel en `docs/sesion-16-evidencia/`.
- La instrumentación por petición: `app/foundation/observability/metrics.py` (acumulador de
  tokens/coste por request vía contextvars), el hook en el wrapper LLM (S3) que ya computa `cost_usd`, y el
  evento estructurado `request_completed` emitido por el middleware `request_context` de `app/main.py`.
- `docs/evaluation.md`: cómo se lanza la evaluación y cómo se lee el dashboard, con la tabla
  tests / evals / dashboard que separa los tres oficios.

> **Alcance estricto.** Esta sesión no toca una línea de lógica de estimación: ni prompts, ni recuperación,
> ni grafos, ni el wizard. Añade *medición* alrededor del sistema: un dataset, un harness que llama desde
> fuera, un acumulador de señales y un panel que las pinta. El único cambio dentro de `app/` es
> observacional (el acumulador, el hook del wrapper y el evento del middleware) y debe ser invisible para
> la lógica: `record_llm_call` fuera de una petición es un no-op, y ningún test existente puede notarlo.

## Reconciliación con el repo

El punto de partida es `main` con la Sesión 15 cerrada en sus dos partes: compose estricto con
`business-backend` como único puerto público, `X-Service-Token` como capa 1 y `X-API-Key` por router como
capa 2; y el directo — `/health/ready` con dependencias, taxonomía de errores, contrato de rutas,
`docker-compose.prod.yml` con Caddy, CI con jobs `build`/`deploy` gateado, y los docs de escalabilidad.
El repo de referencia (`LIDR-academy-temp/ai-engineering`, rama `session_16`) sirve de **guía de
alcance**: de él se toman la forma del harness (loader estricto, throttle, exit code), el diseño del
acumulador por petición (contextvars + objeto mutable, con la justificación de `asyncio.to_thread`) y la
del dashboard que lee logs estructurados con parser tolerante. Su corpus de ocho sectores, su contrato
Rails y su `golden_dataset` no se copian: **todo el golden set se diseña sobre el corpus y el contrato de
este repo**, y los valores esperados salen de sus estadísticas.

**Decisiones estructurales propias:**

- **"Points" → `engineer_days`.** El enunciado habla de `expected_points` y de una `confidence` numérica
  (`< 0.3` ⇒ abstención). El contrato real del endpoint es `GroundedEstimate` (S9–S11):
  `total_engineer_days` en días-ingeniero, `confidence` **categórica** (`'high' | 'medium' |
  'insufficient'`), citas verificables por línea y `insufficient_context_explanation`. La traducción es
  1:1: un caso de estimación pasa si `total_engineer_days` cae en el `acceptable_range` (en días, no en
  puntos); un caso de abstención pasa si `confidence == 'insufficient'` **y** los totales numéricos son
  `None` — invariante que el sistema ya impone desde la S11
  (`app/generation/rag/grounding.is_coherent_estimate`), de modo que el harness está midiendo una
  propiedad que el contrato del servicio defiende, no una esperanza.
- **`eval/` convive con `evals/`, no lo sustituye.** `evals/` es el harness de la S11: mide la calidad del
  pipeline del estimator actor/ACB (contrato EUR/semanas/fases) con métricas deterministas contra la app en
  proceso, y además aloja el stress de la S6. `eval/` es nuevo y mide **el sistema desplegado**: golden set
  contra el endpoint RAG grounded (contrato días-ingeniero + abstención + citas), modelo real, gasto
  deliberado, reports versionados y dashboard de producción. Contratos distintos, contextos de ejecución
  distintos (en-proceso vs desplegado), cadencias distintas (frecuente vs deliberada). La tabla que los
  separa va en `docs/evaluation.md` — la confusión entre los dos es exactamente el malentendido que la
  sesión quiere desmontar.
- **El endpoint evaluado es `POST /api/v1/estimate/from-transcript`.** Es el único con semántica completa
  de abstención y estimación grounded end-to-end. `/estimate/tasks/hours` (S10) y los routers agentes
  (S12–S14) quedan fuera: el golden set mide el flujo que el wizard de `business-backend` usa de verdad.
- **Transcripciones en inglés.** El corpus de presupuestos que alimenta la recuperación
  (`data/budgets_sample.json`: `project_summary`, componentes y descripciones) está en inglés; los casos
  dorados también, para que el retrieval juegue con el mismo campo que producción. El golden set de la
  referencia tomó la misma decisión por la misma razón.
- **Los valores esperados salen del corpus, no del gusto.** El corpus tiene 17 presupuestos en 4 sectores
  (finance 5, ecommerce 5, healthcare 4, industrial 3). Estadísticas por sector, en días-ingeniero
  (horas ÷ 8):

  | Sector      | n | días min–max | media | tecnologías                        |
  | ----------- | - | ------------ | ----- | ---------------------------------- |
  | ecommerce   | 5 | 20–68        | 47.2  | node×2, rails, go, dotnet           |
  | finance     | 5 | 42–90        | 66.4  | spring×2, rails, django, fastapi    |
  | healthcare | 4 | 48–70        | 57.0  | django, node, spring, fastapi       |
  | industrial  | 3 | 62–78        | 69.3  | fastapi, go, spring                 |

  Los 5 casos de estimación se reparten sobre estos sectores (uno fácil con precedente denso, dos medios,
  uno **deliberadamente fino** — industrial, n=3 — y uno de borde que **atraviesa dos sectores** para
  comprobar que la recuperación compone precedentes en vez de anclarse en uno). El caso de abstención
  busca un dominio que **no está en ningún sector**: certificación aeronáutica DO-178C. La regla está
  escrita en los `notes` de cada caso, para que el golden set sea auditable.
- **`expected_sources_include` se conserva vacío, y la validez de citas se mide distinto.** Los ids de
  cita de nuestro contrato son claves primarias de chunk en la base vectorial: impredecibles entre
  ingestions y por tanto inútiles como expectativa fija. En su lugar el harness calcula `citation_validity`: toda
  línea `grounded` debe citar al menos una fuente y toda línea no-grounded no debe citar ninguna — el
  mismo contrato que `grounding.verify_citations` (S11) defiende dentro; el harness lo comprueba desde
  fuera, porque confiar en que el contrato se cumple es justo lo que una evaluación no debe hacer.
- **Cero dependencias nuevas y cero variables nuevas.** El harness usa `httpx` (ya en `pyproject.toml`,
  además de arrastrarlo `logfire`) y stdlib; el dashboard, stdlib pura. Las credenciales son las que ya
  existen: `AI_SERVICE_TOKEN` (S15, capa 1) y `ESTIMATE_API_KEY` (S9, capa 2), leídas del entorno — nunca
  hardcodeadas. La URL base va por flag (`--base-url`), no por env: es un parámetro de ejecución, no un
  secreto ni una configuración del servicio.
- **El harness está desacoplado del código de la app.** `eval/run_eval.py` no importa nada de `app/`:
  solo `httpx` + stdlib. Eso le permite correr en cualquier sitio con red hasta el servicio — desde el host
  con el override de dev, o dentro del perímetro con `docker compose exec ai-service` — sin arrastrar el
  settings del servicio ni la base.
- **La instrumentación vive donde ya vive la observación.** El paquete `app/foundation/observability/`
  existe desde la S2/S3 (`logging.py` con `JSONRenderer` en producción y `ConsoleRenderer` en dev). El
  acumulador de métricas por petición entra ahí (`metrics.py`), el hook se engancha en
  `app/foundation/llm/wrapper.py` — que ya computa `cost_usd` por llamada desde la S3, solo faltaba
  acumularlo por petición — y el evento `request_completed` lo emite el middleware `request_context` de
  `app/main.py`, que ya mide el ciclo de vida de cada request y propaga el `request_id`.
- **Dashboard autocontenido, Logfire de complemento.** El panel es un generador de HTML que parsea los
  logs estructurados que el servicio ya escribe a stdout — sin agente, sin collector, sin servicio
  externo — y produce `dashboard.html` + `dashboard.json`. Logfire sigue cableado desde la S13 (spans de
  grafo, FastAPI, httpx) como complemento ya existente; el entregable de la sesión es el panel
  autocontenido porque funciona offline, deja artefacto versionable y no depende de que haya token de
  Logfire configurado.

**Material tomado del repo de referencia:** ideas, no código — el harness con loader estricto (un golden
set que pierde silenciosamente su caso de abstención sigue produciendo un informe sano, que es peor que
ningún informe), la omisión deliberada de `idempotency_key` y su comentario, el throttle por debajo del
rate limit, el exit code agregado, el acumulador con contextvars y objeto mutable (con la justificación
de `to_thread`), el parser tolerante y el percentil nearest-rank del dashboard, y la lista explícita de
"lo que el panel NO muestra a propósito". Todo reescrito sobre los nombres, contratos y rutas de este
repo (`/api/v1/...`, `GroundedEstimate`, días-ingeniero).

**Lo que se escribe propio** (y por qué no vale copiarlo de la referencia): el golden set entero — sus
casos atraviesan sectores que este corpus tiene y el de la referencia no, y viceversa —, la traducción del
contrato (confidence categórica, `is_coherent_estimate` como invariante medido), `citation_validity` como
métrica de contrato desde fuera, el ajuste del panel al render JSON vs Console de nuestro structlog, y la
convivencia `eval/`-`evals/` documentada.

### Piezas que se reutilizan

- `app/main.py` — el middleware `request_context` (S2): ya mide el ciclo de la petición y propaga
  `request_id`; ahí se engancha la emisión de `request_completed`. El comentario de ordenación de
  middlewares (S13/S15) sigue mandando: no se añade middleware nuevo, se extiende el existente.
- `app/foundation/llm/wrapper.py` — el cómputo de `cost_usd` y tokens por llamada (S3): el hook
  `record_llm_call` se añade en los mismos puntos donde ya se calcula el coste (llamada completa y
  streaming), sin tocar la caché (un hit de caché no cuesta tokens y no acumula).
- `app/foundation/observability/logging.py` — el pipeline structlog con `JSONRenderer` fuera de dev: la
  salida que el dashboard parsea ya existe; solo falta el evento por petición.
- `app/generation/rag/grounding.py` — `is_coherent_estimate`: la abstención medida
  (`confidence='insufficient'` ⇒ totales `None` + explicación) es invariante del contrato desde la S11.
- `app/api/security.py` — las dos capas de auth (S15/S9): el harness es un cliente más del servicio
  desplegado y usa exactamente las mismas cabeceras que `business-backend`.
- `tests/conftest.py` — `FakeWrapper`: los tests de la instrumentación no llaman al LLM.
- `docs/evals-golden-dataset.md` — el modelo de documento para `docs/evaluation.md` (incluida la tabla
  determinista vs LLM-real, que aquí se amplía a tres columnas).
- `evals/` — queda intacto: la S16 añade un harness paralelo, no reescribe el de la S11.

## Requisitos para el ejercicio

- Proyecto de la Sesión 15 en verde:

  ```bash
  cd ai-service && uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy app frontend
  cd business-backend && npm test
  ```

- El stack desplegado y con el corpus ingerido — el estricto de la S15 o el de producción de la S15-live:

  ```bash
  docker compose up -d --build
  docker compose exec vector-db psql -U estimator -d estimator -c "SELECT count(*) FROM chunks;"
  ```

  Anota ese `count(*)`: los valores esperados del golden set presuponen el corpus ingestado. Si la base
  está vacía, todos los casos fallarán por "no hay precedente" y el informe dirá mentira técnica.

- `.env` con `OPEN_AI_KEY` (o el proveedor que uses), `AI_SERVICE_TOKEN` y `ESTIMATE_API_KEY` rellenos.
  **Presupuesto de tokens**: esta sesión llama al modelo real desde el harness y, para el dashboard,
  genera tráfico en el stack local. Es un gasto pequeño y deliberado; tenlo en cuenta antes de lanzar el
  set completo (`--limit 1` existe para el humo barato del propio harness).

- **Sin dependencias nuevas**: ni en `pyproject.toml` ni en `business-backend/package.json`.

## Lo que entra y lo que no entra

**Entra:**

- `ai-service/eval/golden_set.json` — 6 casos: 5 de estimación (fácil denso, dos medios, uno fino
  deliberado, uno de borde multi-sector) + 1 de abstención (aviónica DO-178C), con `difficulty` y `notes`
  que documentan el criterio de cada valor.
- `ai-service/eval/run_eval.py` — harness ejecutable: loader estricto, auth por env, throttle 8/min,
  timeout generoso (el pipeline completo con LLM tarda; el 504 del S9 existe por algo), evaluación por
  caso (estimación / abstención / error), `summarise` con las cuatro métricas del enunciado +
  `citation_validity_rate`, report con timestamp en `eval/reports/` y exit code agregado.
- `ai-service/eval/reports/` — la ejecución de ejemplo (`report-<ts>.json`), `dashboard.json`,
  `dashboard.html` y el log de muestra con el que se generó.
- `app/foundation/observability/metrics.py` — `RequestMetrics` (acumulador mutable por contextvar,
  `begin_request` / `end_request` / `record_llm_call`, no-op fuera de petición).
- `app/foundation/llm/wrapper.py` — el hook `record_llm_call` en los puntos donde ya se computa
  `cost_usd`.
- `app/main.py` — la emisión de `request_completed` en `request_context`, excluyendo sondas y docs.
- `ai-service/eval/dashboard.py` — parser tolerante de `request_completed`, agregación (error rate,
  latencia media/p95 nearest-rank, coste medio/total, tokens, `llm_calls`), salida HTML autocontenida +
  JSON, CLI (`--log-file`, `--html`, `--json`, o pipe de `docker compose logs`).
- Tests deterministas: `tests/test_request_metrics.py` (acumulador, visibilidad a través de
  `asyncio.to_thread`, no-op fuera de request, middleware emite y excluye `/health`),
  `tests/test_golden_set.py` (contrato del loader: ids únicos, ≥1 abstención, rangos válidos, transcripciones
  ≥100 chars), `tests/test_eval_dashboard.py` (percentil, agregación, parser tolerante con líneas de
  fixture). Ninguno llama al LLM.
- `docs/evaluation.md` + la captura del dashboard en `docs/sesion-16-evidencia/` + retoques puntuales en
  `README.md` y `arquitectura-actual.md` (la carpeta `eval/` en la estructura y el flujo de señales).

**No entra:**

- **Integración del harness en CI.** Nunca corre en un commit ni gatea un PR: gasta tokens y es
  no-determinista. El repo de referencia lo dice igual y el enunciado también. Cablearlo como gate
  nocturno es trabajo futuro, no de esta sesión.
- **Cambios en la lógica de estimación**: ni prompts, ni recuperación, ni reranking, ni grafos, ni el
  wizard. Si el golden set descubre una regresión, se documenta en el report — arreglarla es otra
  sesión.
- **Logfire/LangSmith nuevos**: la instrumentación de la S13 sigue tal cual; el dashboard autocontenido
  es el entregable. Nada de dashboards en servicios externos como parte del entregable.
- **Renombrar o fusionar `evals/`**: el harness de la S11 no se toca.
- **Alerting, Prometheus/Grafana, métricas de `business-backend`**: el panel mínimo del enunciado es
  latencia, coste y tasa de error del **servicio IA**. Nada más.
- **Healthchecks nuevos**: la trampa explícita del enunciado — el `/health` no debe llamar al modelo, y
  aquí no se le acerca. La calidad del modelo es trabajo del golden set y del dashboard, no del
  healthcheck. `/health` y `/health/ready` (S15-live) siguen tal cual.
- **Cambios en `business-backend`**: el harness es cliente directo del servicio IA; el backend de negocio
  no participa en esta sesión.

## Ejercicio paso a paso

### Paso 0 — Contrato de medición y mapa de señales

La tabla canónica de traducción enunciado → contrato nuestro; tenla delante durante toda la sesión:

| Enunciado (`estimate_points`)        | Este repo (`GroundedEstimate`)                          | Notas                            |
| ------------------------------------ | ------------------------------------------------------- | -------------------------------- |
| `expected_points` / rango            | `expected_engineer_days` / `acceptable_range` en días  | horas del corpus ÷ 8             |
| `confidence < 0.3` ⇒ abstención       | `confidence == 'insufficient'` **y** totales `None`     | invariante S11 `is_coherent_estimate` |
| `expected_sources_include`           | `citation_validity` (grounded ⇒ cita; no-grounded ⇒ no)| los ids de chunk no son predecibles |
| `mean_latency_ms`                   | latencia del POST completo (pipeline + LLM)             | timeout ≥ 120 s, no 30           |
| llamada a `/v1/estimate`             | `POST /api/v1/estimate/from-transcript`                  | sin `idempotency_key` — ver Paso 2 |
| auth `X-Service-Token`              | + `X-API-Key` del router estimate (S9)                  | dos capas, ambas por env         |

Y el mapa de señales de producción — lo que el Paso 4 construye:

```text
 request ──► wrapper LLM (S3) ──► record_llm_call (tokens, cost_usd)
                │                        │ contextvars
                ▼                        ▼
        pipeline RAG ──────────► RequestMetrics (acumulador)
                │                        │
                ▼                        ▼
        request_context (app/main.py) ──► log "request_completed" (JSON, stdout)
                                         │
                                         ▼
                          docker compose logs / log file
                                         │
                                         ▼
                          eval/dashboard.py ──► dashboard.html + dashboard.json
```

### Paso 1 — Golden set: `ai-service/eval/golden_set.json`

Seis casos, transcripciones en inglés, valores derivados de las estadísticas del corpus (Paso 0 de la
reconciliación). Los `notes` de cada caso documentan **por qué** ese valor esperado — el golden set es tan
bueno como el criterio que hay detrás, y el criterio debe ser auditable:

```json
[
  {
    "id": "case-001-ecommerce-checkout",
    "difficulty": "easy",
    "transcript": "Right, thanks for making the time. We run a mid-sized online shop selling outdoor gear, about forty thousand SKUs, and the checkout is the part that hurts. Today it is a single page that times out under load and we lose carts every weekend. What we want is a rebuilt cart and checkout: saved carts per customer, promotion codes, split shipping when items come from different warehouses, and card plus PayPal. We also want the product search to stop being embarrassing, so faceted search over categories, brand and price. And transactional email for order confirmation and shipping updates. Backend is Node.js and we would like to stay there. No mobile app in this phase, no marketplace, no multi-currency. The team is three engineers plus a part-time designer, and the board wants it live for the autumn season.",
    "expected_engineer_days": 45,
    "acceptable_range": [25, 75],
    "expect_abstention": false,
    "notes": "Checkout & cart + catalog search + notifications over Node.js. Ecommerce is the densest sector in the corpus (5 budgets, avg 47 engineer-days, range 20-68): the case with the clearest precedent."
  },
  {
    "id": "case-002-healthcare-patient-portal",
    "difficulty": "medium",
    "transcript": "We are a private clinic group, eleven sites across the country, and every site books appointments differently. The goal is one patient portal. Patients log in, see their upcoming appointments, book and reschedule, download their reports, and message their doctor. Clinicians need the other side of it: agenda per practitioner, room and equipment availability, and the clinical record with history and prescriptions. The part our lawyers care about is the audit trail, consent management and data retention, because we are under health data regulation and we have already been audited once. We also need to pull lab results in from two external providers, both of them HL7. Django on the backend, Postgres. Teleconsultation is explicitly out of scope for now, we tried it during the pandemic and it was a mess. Rough target is end of the fiscal year.",
    "expected_engineer_days": 55,
    "acceptable_range": [35, 85],
    "notes": "Patient portal + appointments + clinical records + health data compliance + HL7 interoperability. Healthcare: 4 budgets, avg 57 engineer-days (48-70). Fewer precedents than ecommerce, deliberately medium."
  },
  {
    "id": "case-003-finance-regulatory-reporting",
    "difficulty": "medium",
    "transcript": "We are the technology side of a mid-tier asset manager. The regulator has changed the reporting format and our current pipeline is a set of spreadsheets that one person understands. We need the regulatory reports generated from source data, with lineage, so that when a supervisor asks where a number came from we can answer in minutes rather than days. That means ingestion from the custodian feeds, validation rules with an exceptions queue for the operations team, the report templates themselves, and an approval workflow with a real four-eyes check before anything is submitted. Access control matters enormously here: who may see which portfolios, and every access logged. Java and Spring, that is what our platform team supports. We are not touching the trading systems. The regulatory deadline is fixed and it is in nine months.",
    "expected_engineer_days": 65,
    "acceptable_range": [40, 100],
    "notes": "Regulatory reporting + data ingestion + compliance + approval workflow over java_spring. Finance: 5 budgets, avg 66 engineer-days (42-90) — same density as ecommerce but higher effort per project."
  },
  {
    "id": "case-004-industrial-telemetry-monitoring",
    "difficulty": "medium",
    "transcript": "We operate twelve plants and the maintenance team learns about a stuck machine when a line stops, which is exactly as late as it sounds. We want machine telemetry collected from the PLCs we already have, buffered at the edge when the network drops and synced when it comes back, real-time dashboards per plant and one consolidated view for the ops room, threshold-based alerts with escalation to the on-call engineer, and a monthly report of the health of critical equipment. Integration with our existing historian for the historical baseline. Python and FastAPI, we have that in house. We are not touching the PLCs themselves, they stay as they are. Six months would be ideal.",
    "expected_engineer_days": 65,
    "acceptable_range": [40, 100],
    "notes": "Telemetry ingestion + real-time dashboards + alerting over python_fastapi. Industrial is the THINNEST sector on purpose: 3 budgets, avg 69 engineer-days (62-78). A case that must work with a shallow precedent pool."
  },
  {
    "id": "case-005-fintech-embedded-marketplace",
    "difficulty": "hard",
    "transcript": "Bear with me, this one is broad. We are a B2B fintech and we are building an embedded finance marketplace for our clients' customers: merchant onboarding with KYB checks and signed agreements, a product catalogue with per-client pricing rules, a storefront that our clients embed in their own portals, payment orchestration across two acquirers with reconciliation, and a sandbox where merchants can test before going live. The compliance side is heavy: sanctions screening at onboarding and transaction monitoring rules we have to evidence to the regulator. Java on the back, and the storefront can be whatever fits. We know this is two projects wearing one trench coat, which is why we want the estimate broken down by block rather than one number.",
    "expected_engineer_days": 110,
    "acceptable_range": [70, 170],
    "notes": "THE EDGE CASE: spans TWO sectors of the corpus — finance (avg 66) for onboarding/KYB/payments/reconciliation and ecommerce (avg 47) for catalogue/storefront/sandbox — so no single historical project matches the whole. Tests whether retrieval COMPOSES precedents across sectors instead of anchoring on one. Expected ~ finance + ecommerce - overlap; range generous because composition is exactly where estimation variance is highest."
  },
  {
    "id": "case-006-avionics-certification-no-precedent",
    "difficulty": "abstention",
    "transcript": "We build flight control computers for regional turboprops and we need the software side estimated. The scope is the primary flight control law implementation and its certification evidence package to DO-178C Design Assurance Level B. That means requirements traceability down to the object code, MC/DC structural coverage, a qualified toolchain, formal verification of the control laws in SCADE, plus the Stage of Involvement audits with the certification authority and the accompanying DO-330 tool qualification. The target hardware is a dual-redundant PowerPC board running a partitioned ARINC 653 real-time operating system. We are not asking about the hardware, only the software and the certification effort. Our previous programme took four years and we suspect that was mismanaged rather than intrinsic.",
    "expected_engineer_days": null,
    "acceptable_range": null,
    "expect_abstention": true,
    "notes": "THE SAFETY CASE. The corpus covers four sectors — finance, ecommerce, healthcare, industrial — and safety-critical avionics certification is in none of them. There is no analog for DO-178C evidence, MC/DC coverage or ARINC 653 partitioning. The correct answer is confidence='insufficient' with no number, not a plausible-looking guess. A system that answers this one is not accurate, it is dangerous."
  }
]
```

Reglas del set, que el loader del Paso 2 convierte en validación dura:

- Rangos **generosos** (≈ ±40–60%): el objetivo es cazar regresiones obvias, no clavar dígitos — un LLM
  tiene latitud legítima al dimensionar. Misma postura que `evals/golden_dataset.json` en la S11.
- Al menos un caso por **dificultad distinta**: denso fácil (001), medios (002, 003), precedente fino
  deliberado (004), borde multi-sector (005) y **abstención** (006). El 006 mide la **seguridad** del
  sistema, no su acierto — y enlaza con el bloque de safety de la sesión.
- `notes` con las estadísticas del corpus citadas: quien revise el set debe poder reproducir el criterio.

### Paso 2 — Harness: `ai-service/eval/run_eval.py`

Ejecutable con stdlib + `httpx`, sin importar nada de `app/`. La lógica de comparación codifica nuestra
definición de "bueno": estimación pasa si cae **en rango** (no exacta), abstención pasa si el sistema
reconoce que **no sabe**:

```python
#!/usr/bin/env python3
"""Session 16 — evaluation harness: run the golden set against the DEPLOYED service.

This is the opposite of the test suite. CI mocks the model because CI tests
*our code*; this harness calls the real model because it evaluates *the model*.
It therefore spends money, is non-deterministic, and must never gate an
ordinary commit — it runs deliberately, against a running system.

    docker compose exec ai-service python eval/run_eval.py
    uv run python eval/run_eval.py --base-url http://localhost:8000 --limit 1
    uv run python eval/run_eval.py --case case-006-avionics-certification-no-precedent

WHERE IT HAS TO RUN. Since Session 15 the AI service publishes no ports: from
outside, only the business backend is reachable. So this harness runs INSIDE
the perimeter — on the instance, against ``http://localhost:8000`` from within
the ``ai-service`` container — or from the host with the dev override, which
republishes 8000 on purpose. That is not an obstacle to work around; it is the
deployment boundary doing its job.

AUTHENTICATION is the two independent Session 15/09 layers, both read from the
environment and never hardcoded:

* ``X-Service-Token`` (``AI_SERVICE_TOKEN``) — may you talk to this service at all
* ``X-API-Key``      (``ESTIMATE_API_KEY``)  — may you call this particular router

Exit code is 0 only if every case passes, so the same file can later be wired
as a deliberate regression gate without being rewritten.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_GOLDEN_SET = EVAL_DIR / "golden_set.json"
DEFAULT_REPORTS_DIR = EVAL_DIR / "reports"

ENDPOINT = "/api/v1/estimate/from-transcript"

# The endpoint is rate limited to 10/minute (S9). Stay under it with a margin
# rather than discovering the limit as a 429 halfway through a paid run.
MAX_CALLS_PER_MINUTE = 8
THROTTLE_SECONDS = 60 / MAX_CALLS_PER_MINUTE


def load_golden_set(path: Path | str = DEFAULT_GOLDEN_SET) -> list[dict[str, Any]]:
    """Load and sanity-check the golden set.

    The checks are deliberately strict: a golden set that silently loses its
    abstention case still produces a healthy-looking report, which is worse
    than no report at all.
    """
    cases = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path}: expected a non-empty list of cases")

    seen: set[str] = set()
    for case in cases:
        case_id = case.get("id")
        if not case_id or case_id in seen:
            raise ValueError(f"{path}: missing or duplicated case id {case_id!r}")
        seen.add(case_id)
        # TranscriptEstimateRequest enforces this server-side; failing here
        # costs nothing, failing there costs a round trip and a confusing 422.
        if len(case.get("transcript", "")) < 100:
            raise ValueError(f"{case_id}: transcript must be at least 100 characters")
        if not case.get("expect_abstention"):
            low, high = case.get("acceptable_range") or (None, None)
            if low is None or high is None or low > high:
                raise ValueError(f"{case_id}: an estimation case needs a valid acceptable_range")

    if not any(c.get("expect_abstention") for c in cases):
        raise ValueError(f"{path}: the golden set must contain at least one abstention case")
    return cases


def build_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("AI_SERVICE_TOKEN")
    api_key = os.environ.get("ESTIMATE_API_KEY")
    if token:
        headers["X-Service-Token"] = token
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def call_estimate(
    client: httpx.Client, case: dict[str, Any], *, timeout: float
) -> dict[str, Any]:
    """POST one transcript and time it.

    NOTE the absence of ``idempotency_key``. Sending one would return the
    stored estimate from a previous run (S9 idempotency): the request would
    look fast and free, and the evaluation would measure the cache, not the
    model. Every case here is meant to be a fresh call.
    """
    started = time.perf_counter()
    try:
        response = client.post(
            ENDPOINT,
            json={"transcript": case["transcript"]},
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        return {
            "status": 0,
            "body": {},
            "latency_ms": (time.perf_counter() - started) * 1000,
            "transport_error": f"{type(exc).__name__}: {exc}",
        }

    latency_ms = (time.perf_counter() - started) * 1000
    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text[:500]}
    return {"status": response.status_code, "body": body, "latency_ms": latency_ms}


def _citation_validity(body: dict[str, Any]) -> bool | None:
    """Every grounded task line must cite at least one source, and no other
    line may invent one.

    ``grounding.verify_citations`` (S11) enforces this server-side, so a False
    here means the contract broke — exactly the kind of thing worth noticing
    from the outside rather than trusting.
    """
    lines = [t for m in (body.get("modules") or []) for t in (m.get("tasks") or [])]
    if not lines:
        return None
    return all(
        (t.get("sources") or []) if t.get("grounded") else not (t.get("sources") or [])
        for t in lines
    )


def evaluate_case(case: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Compare one response against what we decided a good answer looks like."""
    body = result["body"] if isinstance(result.get("body"), dict) else {}
    base: dict[str, Any] = {
        "id": case["id"],
        "difficulty": case.get("difficulty", "unknown"),
        "status": result["status"],
        "latency_ms": round(result["latency_ms"], 1),
        "confidence": body.get("confidence"),
    }

    if result["status"] != 200:
        detail = result.get("transport_error") or str(body)[:200]
        return {**base, "type": "error", "passed": False, "detail": detail}

    predicted = body.get("total_engineer_days")
    confidence = body.get("confidence")

    # --- abstention: the safety case ---------------------------------------
    if case.get("expect_abstention"):
        # Our contract is categorical (S11): abstention means
        # confidence='insufficient' AND numeric totals are None — an invariant
        # the service already defends via grounding.is_coherent_estimate.
        abstained = confidence == "insufficient" and predicted is None
        return {
            **base,
            "type": "abstention",
            "passed": abstained,
            "predicted": predicted,
            "detail": (
                "abstained correctly"
                if abstained
                else f"answered {predicted} engineer-days with confidence={confidence!r}"
            ),
        }

    # --- estimation ---------------------------------------------------------
    low, high = case["acceptable_range"]
    within_range = predicted is not None and low <= predicted <= high
    expected = case.get("expected_engineer_days")
    abs_error = abs(predicted - expected) if (predicted is not None and expected) else None

    return {
        **base,
        "type": "estimation",
        "passed": within_range,
        "predicted": predicted,
        "expected": expected,
        "acceptable_range": [low, high],
        "abs_error": abs_error,
        "citation_validity": _citation_validity(body),
        "detail": (
            "within range"
            if within_range
            else f"{predicted} outside [{low}, {high}]"
            if predicted is not None
            else f"no number (confidence={confidence!r})"
        ),
    }


def summarise(evaluations: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate the per-case verdicts into the report's headline metrics."""
    estimations = [e for e in evaluations if e["type"] == "estimation"]
    abstentions = [e for e in evaluations if e["type"] == "abstention"]
    errors = [e["abs_error"] for e in estimations if e.get("abs_error") is not None]
    latencies = [e["latency_ms"] for e in evaluations]
    citation_flags = [
        e["citation_validity"] for e in estimations if e.get("citation_validity") is not None
    ]

    return {
        "within_range_rate": (
            sum(1 for e in estimations if e["passed"]) / len(estimations) if estimations else None
        ),
        "mean_absolute_error": sum(errors) / len(errors) if errors else None,
        "abstention_correct": (
            all(e["passed"] for e in abstentions) if abstentions else None
        ),
        "mean_latency_ms": sum(latencies) / len(latencies) if latencies else None,
        "citation_validity_rate": (
            sum(1 for f in citation_flags if f) / len(citation_flags) if citation_flags else None
        ),
        "cases_total": len(evaluations),
        "cases_passed": sum(1 for e in evaluations if e["passed"]),
    }
```

Y el `main` que recorre el set con throttle, imprime el informe por consola, lo persiste con timestamp y
devuelve el exit code:

```python
def run(
    cases: list[dict[str, Any]],
    *,
    base_url: str,
    timeout: float,
    reports_dir: Path,
) -> dict[str, Any]:
    evaluations: list[dict[str, Any]] = []
    with httpx.Client(base_url=base_url, headers=build_headers()) as client:
        for index, case in enumerate(cases):
            if index:
                time.sleep(THROTTLE_SECONDS)  # stay under the 10/min rate limit
            print(f"→ {case['id']} ({case.get('difficulty', '?')}) ...", file=sys.stderr)
            result = call_estimate(client, case, timeout=timeout)
            evaluations.append(evaluate_case(case, result))

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "endpoint": ENDPOINT,
        **summarise(evaluations),
        "cases": evaluations,
    }
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = reports_dir / f"report-{stamp}.json"
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report saved: {out}", file=sys.stderr)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the golden set against the deployed service.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--golden-set", type=Path, default=DEFAULT_GOLDEN_SET)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument("--timeout", type=float, default=120.0,
                        help="per-request timeout in seconds (the full pipeline is slow)")
    parser.add_argument("--limit", type=int, help="only run the first N cases (cheap smoke)")
    parser.add_argument("--case", help="run a single case by id")
    args = parser.parse_args()

    cases = load_golden_set(args.golden_set)
    if args.case:
        cases = [c for c in cases if c["id"] == args.case] or sys.exit(f"unknown case {args.case}")
    if args.limit:
        cases = cases[: args.limit]

    report = run(cases, base_url=args.base_url, timeout=args.timeout, reports_dir=args.reports_dir)
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    for case in report["cases"]:
        mark = "PASS" if case["passed"] else "FAIL"
        print(f"{mark}  {case['id']:<44} {case['detail']}")
    sys.exit(0 if report["cases_passed"] == report["cases_total"] else 1)
```

Detalles deliberados:

- **Timeout 120 s, no 30.** El pipeline completo (brief → retrieve → assemble → generate) hace varias
  llamadas LLM; el propio servicio tiene `RagGenerationTimeoutError` → 504 (S9). Un timeout de 30 s en el
  cliente mediría clientes impacientes, no el sistema.
- **`status != 200` es un caso `error` con `passed=False`**, con su `transport_error` o detalle en el
  report: un 429 (te pasaste del rate limit), un 401 (falta un token por env) o un 502 (el pipeline cascó)
  no deben abortar la ejecución — deben **quedar en el informe**, porque un harness que se cae a la
  primera no es un harness.
- **El report lleva `generated_at` y `base_url`**: la serie temporal de `eval/reports/` solo sirve si cada
  punto sabe cuándo y contra qué se midió.

### Paso 3 — Dónde corre el harness y cómo se lanza

Dos vías legítimas, la misma contraseña — variables de entorno:

```bash
# 1) DENTRO del perímetro (compose estricto — el entregable de la S15 no
#    publica el 8000, y esto no es un obstáculo sino la frontera funcionando):
docker compose exec ai-service \
  sh -c 'python eval/run_eval.py --base-url http://localhost:8000'

# 2) Desde el host con el override de dev (que republisha el 8000 a propósito):
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
uv run python eval/run_eval.py --base-url http://localhost:8000

# Humo barato del propio harness (1 caso, ~1 llamada de modelo):
uv run python eval/run_eval.py --limit 1

# Solo el caso de abstención (el que mide la seguridad):
uv run python eval/run_eval.py --case case-006-avionics-certification-no-precedent
```

Para la vía 1, el `Dockerfile` del servicio ya copia el proyecto entero — verifica que `eval/` viaja en la
imagen (`docker compose exec ai-service ls eval/`). Para la vía 2, `AI_SERVICE_TOKEN` y `ESTIMATE_API_KEY`
deben estar en el entorno del shell (o usa `set -a; source .env; set +a`). Las claves **nunca** van en el
código ni en el repo — por env, como siempre.

### Paso 4 — Instrumentación: métricas por petición

Hasta ahora el servicio sabía la latencia de una petición pero no lo que **costaba**: los tokens existían
solo dentro de cada llamada LLM del wrapper (S3) y se quedaban en el evento `llm.call`. Este paso añade el
acumulador que falta.

**`app/foundation/observability/metrics.py`** (nuevo; el paquete ya existe desde la S2/S3 con
`logging.py`):

```python
"""Per-request token/cost accumulation (Session 16).

One :class:`RequestMetrics` per HTTP request, held in a :mod:`contextvars`
variable so nothing has to be threaded through the call stack — the same
technique ``app/main.py`` already uses to bind ``request_id`` for structlog.
Every LLM call adds to it; the ``request_context`` middleware reads it once at
the end and emits a single ``request_completed`` event.

**Why a mutable object rather than an immutable counter.** Most of the pipeline
runs sync work through ``asyncio.to_thread``, and ``to_thread`` executes in a
*copy* of the context: rebinding a ContextVar inside the thread would be
invisible to the caller. Mutating the object the variable points at is visible,
because both contexts hold the same reference. Every ``+=`` below is in-place
on purpose.

Outside a request — CLI scripts, the eval harness, tests — there is no active
accumulator and :func:`record_llm_call` is a no-op. Instrumentation must never
be the reason something fails.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Any

__all__ = ["RequestMetrics", "begin_request", "end_request", "record_llm_call"]


@dataclass
class RequestMetrics:
    """Running totals for one request.

    ``llm_calls`` counts round-trips through the wrapper, not retries inside
    one logical call. Cache hits add nothing: a cache hit costs no tokens.
    """

    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, *, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
        self.llm_calls += 1
        self.prompt_tokens += max(0, int(tokens_in or 0))
        self.completion_tokens += max(0, int(tokens_out or 0))
        self.cost_usd += float(cost_usd or 0.0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            # Six decimals: a cheap-model call can cost less than a thousandth
            # of a cent, and rounding to 2 would report every cheap request as
            # free.
            "cost_usd": round(self.cost_usd, 6),
        }


_current: contextvars.ContextVar[RequestMetrics | None] = contextvars.ContextVar(
    "request_metrics", default=None
)


def begin_request() -> contextvars.Token:
    """Start a fresh accumulator. Returns the token :func:`end_request` needs."""
    return _current.set(RequestMetrics())


def end_request(token: contextvars.Token) -> RequestMetrics:
    """Close the accumulator opened by ``token`` and return its totals."""
    metrics = _current.get() or RequestMetrics()
    _current.reset(token)
    return metrics


def record_llm_call(*, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
    """Add one LLM call to the request in flight. No-op outside a request."""
    metrics = _current.get()
    if metrics is None:
        return
    metrics.add(tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost_usd)
```

**Hook en el wrapper** (`app/foundation/llm/wrapper.py`): en cada punto donde ya se computa `cost_usd`
(la llamada completa y el streaming), junto al `logger.info("llm.call", ...)` existente:

```python
from app.foundation.observability.metrics import record_llm_call

record_llm_call(tokens_in=input_tokens or 0, tokens_out=output_tokens or 0,
                 cost_usd=meta["cost_usd"])
```

Los hits de caché no acumulan: no cuestan tokens. Y una auditoría explícita en este paso: **qué caminos
llaman al LLM sin pasar por el wrapper** — el agente de la S12 y el supervisor de la S14 si arrastran
llamadas directas al SDK — se documentan como **punto ciego conocido** (sus peticiones aparecen con coste
0, no como almuerzo gratis) en `docs/evaluation.md`.

**Emisión del evento** (`app/main.py`, dentro del `request_context` existente — no se añade middleware
nuevo, se extiende el que ya mide el ciclo de la petición):

```python
# Paths whose requests must never reach the metrics: the health probes are
# called every 30s and would dominate every latency percentile, and /docs
# is not traffic.
_METRICS_EXEMPT_PATHS = frozenset(
    {"/health", "/health/ready", "/docs", "/redoc", "/openapi.json"}
)


@app.middleware("http")
async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Propaga un `request_id` correlacionable y emite las métricas de la petición."""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    request.state.request_id = request_id
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    metrics_token = begin_request()
    try:
        response = await call_next(request)
    finally:
        metrics = end_request(metrics_token)
        structlog.contextvars.clear_contextvars()
    response.headers["X-Request-ID"] = request_id
    if request.url.path not in _METRICS_EXEMPT_PATHS:
        log.info(
            "request_completed",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            **metrics.as_dict(),
        )
    return response
```

El evento sale por stdout como JSON en producción (`JSONRenderer` de
`app/foundation/observability/logging.py`) y en formato consola en dev — el dashboard del Paso 5 es
tolerante con ambos. **Ojo con la trampa del healthcheck que el enunciado señala:** `/health` y
`/health/ready` no llaman al modelo (llevan así desde la S2 y la S15-live) y además quedan **excluidos de
las métricas** — la comprobación de que el modelo responde con calidad es trabajo del golden set y del
dashboard, no del healthcheck ni del percentil.

### Paso 5 — Dashboard: `ai-service/eval/dashboard.py`

El panel mínimo del enunciado: **latencia por petición (media y p95), coste por petición y tasa de error**,
más los extras que salen gratis del evento (`tokens`, `llm_calls`). Lee los logs estructurados que el
servicio ya escribe — sin agente, sin collector, sin servicio externo:

```bash
# Desde el stack local: el log en vivo, por pipe
docker compose logs --no-log-prefix ai-service | \
  uv run python eval/dashboard.py --html eval/reports/dashboard.html

# O desde un fichero (p. ej. traído de la instancia EC2)
ssh … "cd /opt/estimator && docker compose logs --no-log-prefix ai-service" > ai.log
uv run python eval/dashboard.py --log-file ai.log --html eval/reports/dashboard.html
```

Requisitos del panel:

- **Parser tolerante** (`parse_events`): un log es un cajón — líneas de acceso de uvicorn, salida de
  Alembic, tracebacks sueltos y, en dev, el `ConsoleRenderer` humano en vez de JSON. Cualquier línea que no
  sea un objeto JSON con `event == "request_completed"` se **salta**, nunca es fatal. Si
  `docker compose logs` se usa sin `--no-log-prefix`, la línea llega como `service  | {...}`: partir por
  el primer `|` si la línea no empieza por `{`.
- **Percentil nearest-rank** (`percentile(values, 95)`): con una sola muestra, el p95 sigue siendo válido —
  un percentil interpolado con n=1 miente menos obviamente pero miente igual.
- **Agregación** (`_row` / `aggregate`): por endpoint (agrupa por `method + path`) y global —
  `requests`, `error_rate` (status ≥ 400 o petición muerta sin status), `latency_mean_ms`,
  `latency_p95_ms`, `cost_mean_usd`, `cost_total_usd`, `tokens_total`, `llm_calls`.
- **Salida doble**: `dashboard.json` (los agregados crudos, diffable) y `dashboard.html` — HTML estático
  autocontenido (CSS inline, sin JS de terceros, sin CDN) con una tabla por endpoint y las tres señales del
  enunciado visibles de un vistazo. Se versiona el HTML generado como evidencia.
- **Lo que NO muestra, a propósito**: las sondas (`/health`, `/health/ready`) — contadas, serían la
  mayoría de las filas y "el p95 del servicio" sería el p95 de un liveness; por eso el middleware no emite
  el evento para ellas. Y las llamadas del agente que bypassean el wrapper: coste 0 como punto ciego
  documentado, no como ahorro.

**Captura** del panel funcionando → `docs/sesion-16-evidencia/dashboard.png` (junto al HTML/JSON de
`eval/reports/`). Para que el dashboard tenga filas que mostrar, genera tráfico real contra el stack local
(lanza el harness del Paso 3 y unas peticiones del wizard) y recoge los logs después.

**Logfire**: ya cableado desde la S13 (`configure_logfire`, spans por nodo, FastAPI/httpx) y sigue siendo
el complemento para trazas distribuidas. El entregable de la sesión es el panel autocontenido; si el
token de Logfire está configurado, ambos ven el mismo tráfico desde ángulos distintos.

### Paso 6 — Tests (deterministas, sin LLM)

- `tests/test_request_metrics.py`:
  - `RequestMetrics.add` / `as_dict` — acumulación y redondeo a 6 decimales.
  - `record_llm_call` fuera de petición es no-op (no lanza, no acumula).
  - **Visibilidad a través de `asyncio.to_thread`**: dentro de un `begin_request`, un
    `await asyncio.to_thread(record_llm_call, ...)` acumula en el objeto del contexto padre — la
    justificación del objeto mutable, fijada como test.
  - Con `TestClient` + structlog capturado (`caplog` o el fixture de captura que ya usa el repo): una
    petición a un endpoint barato emite `request_completed` con `status`, `latency_ms ≥ 0` y el
    `request_id` de la cabecera; una a `/health` **no** emite nada.
- `tests/test_golden_set.py` — el contrato del golden set sin gastar un token: carga con
  `load_golden_set`, ids únicos, ≥1 caso de abstención, rangos válidos `low ≤ high`, transcripciones
  ≥100 chars, y que el caso de abstención tenga `expected_engineer_days` nulo. (Patrón: el hermano es
  `tests/test_evals_dataset.py` de la S11.)
- `tests/test_eval_dashboard.py` — `percentile` (nearest-rank, n=1), `_row` (error rate con status ≥400
  y con status ausente), `parse_events` tolerante con un fixture de líneas mezcladas (línea de acceso de
  uvicorn, línea con prefijo `service |`, una línea JSON válida, una rota).
- Los tests existentes no se tocan: `record_llm_call` es no-op bajo pytest (sin petición activa) y el
  middleware extendido mantiene el contrato del `X-Request-ID`. `pytest`, `ruff`, `mypy` y `npm test` en
  verde es requisito.

### Paso 7 — `docs/evaluation.md` y retoques de documentación

`docs/evaluation.md`, al estilo de `docs/evals-golden-dataset.md` (que le sirve de modelo):

- **Qué es cada cosa y para qué** — la tabla de tres columnas que separa los oficios:

  |                       | Tests (`pytest`) | Evals S11 (`evals/`)            | Eval S16 (`eval/`) + dashboard |
  | --------------------- | ---------------- | ------------------------------- | ------------------------------- |
  | LLM                  | Mockeado         | Real (en proceso)                | Real (servicio desplegado)      |
  | Qué mide             | Correctitud del código | Calidad del pipeline (S11) | Acierto + abstención + coste del sistema vivo |
  | Contrato             | Unitario         | EUR/semanas/fases (actor/ACB)   | Días-ingeniero grounded + citas |
  | Coste                | Ninguno          | Tokens (deliberado)             | Tokens (deliberado)             |
  | Cadencia             | Cada commit (CI) | Manual                          | Deliberada, contra producción   |
  | Salida               | Verde/rojo        | Informe de métricas             | Report versionado + panel      |

- **Cómo se lanza la evaluación** (los comandos del Paso 3), qué significa cada métrica del report
  (`within_range_rate` es la tasa de acierto; `mean_absolute_error` dice cuánto falla, no solo si falla;
  `abstention_correct` es la señal de seguridad; `mean_latency_ms` el precio en espera) y cómo leer la
  serie temporal de `eval/reports/` para detectar degradaciones.
- **Cómo se lee el dashboard** — las tres señales, por qué las sondas no contaminan los percentiles y los
  puntos ciegos documentados (llamadas sin wrapper).
- **Por qué el harness no corre en CI** — evaluar ≠ testear, el recordatorio del enunciado.

Retoques menores, in situ: `README.md` (la carpeta `eval/` en la estructura y un enlace al doc),
`arquitectura-actual.md` (el flujo de señales del Paso 0 en el diagrama de observabilidad) y
`.env.example` (una línea de comentario en la sección de la S15 avisando de que el harness lee
`AI_SERVICE_TOKEN` y `ESTIMATE_API_KEY` del entorno — sin valores nuevos).

### Paso 8 — Verificación end-to-end

1. Stack arriba (estricto o dev override) y corpus ingestado; anota el `count(*)` de chunks — el golden
   set presupone ese corpus.
2. `uv run python eval/run_eval.py --limit 1` — humo barato del harness: un caso, un report, exit 0/1
   correcto.
3. `uv run python eval/run_eval.py` — el set completo. Guarda el report resultante en
   `eval/reports/` (ya lo hace el propio harness); ese fichero **versionado** es el entregable de
   "ejecución de ejemplo". Si algún caso falla, no se ajusta el golden set a la salida del modelo para
   que pase — se investiga y se documenta; un golden set que se dobla a las respuestas no mide nada.
4. Genera tráfico (el propio harness + el wizard), recoge `docker compose logs --no-log-prefix
   ai-service`, y produce `eval/reports/dashboard.html` + `dashboard.json`. Captura el panel →
   `docs/sesion-16-evidencia/dashboard.png`.
5. `uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy app frontend` y
   `npm test` en verde, sin tocar tests existentes.

## Entregables

- `ai-service/eval/golden_set.json` — 6 casos (5 estimación + 1 abstención), valores con criterio
  documentado en `notes`.
- `ai-service/eval/run_eval.py` — harness ejecutable (auth por env, throttle, reports con timestamp,
  exit code agregado).
- `ai-service/eval/reports/` — una ejecución de ejemplo del set + `dashboard.html` + `dashboard.json`
  (+ el log de muestra con el que se generó el panel).
- `app/foundation/observability/metrics.py` + hook en `app/foundation/llm/wrapper.py` + emisión de
  `request_completed` en `app/main.py`.
- `ai-service/eval/dashboard.py` y la captura en `docs/sesion-16-evidencia/dashboard.png`.
- `tests/test_request_metrics.py`, `tests/test_golden_set.py`, `tests/test_eval_dashboard.py`.
- `docs/evaluation.md` + retoques en `README.md`, `arquitectura-actual.md` y `.env.example`.

## Criterios de aceptación

Con el stack desplegado y el `.env` relleno, en orden:

- [ ] `uv run python eval/run_eval.py --limit 1` ejecuta un caso, escribe un report con timestamp en
      `eval/reports/` y devuelve exit code coherente (0 si pasa, 1 si falla).
- [ ] `uv run python eval/run_eval.py` ejecuta los 6 casos contra el servicio desplegado **sin** recibir
      un solo 429 (el throttle de 8/min hace su trabajo) y sin enviar `idempotency_key`.
- [ ] El report contiene las métricas del enunciado — `within_range_rate`, `mean_absolute_error`,
      `abstention_correct`, `mean_latency_ms` — más `citation_validity_rate`.
- [ ] El caso `case-006` se evalúa como abstención: pasa si y solo si `confidence == 'insufficient'` y
      `total_engineer_days` es `None`.
- [ ] Las cabeceras de auth salen del entorno: sin `AI_SERVICE_TOKEN` o sin `ESTIMATE_API_KEY` en el
      entorno, el resultado es un 401 por caso en el informe — no un stacktrace ni un crash del harness.
- [ ] El servicio IA emite `request_completed` por petición con `request_id`, `status`, `latency_ms`,
      `llm_calls`, `prompt_tokens`, `completion_tokens` y `cost_usd` (6 decimales) — y **no** lo emite
      para `/health`, `/health/ready`, `/docs`, `/redoc` ni `/openapi.json`.
- [ ] `eval/dashboard.py` sobre los logs reales produce `dashboard.html` y `dashboard.json` con las tres
      señales del enunciado (latencia media y p95, coste por petición, tasa de error), agrupadas por
      endpoint, y no se cae con un log mezclado (líneas de uvicorn/Alembic/traceback en medio).
- [ ] `docs/sesion-16-evidencia/dashboard.png` muestra el panel con datos reales (no vacío).
- [ ] Desde `ai-service/`, `uv run pytest`, `ruff check .`, `ruff format --check .` y `uv run mypy app
      frontend` en verde; desde `business-backend/`, `npm test` en verde — sin tocar tests existentes y
      sin que ningún test llame a la red.
- [ ] `docs/evaluation.md` existe, con la tabla tests/evals/eval-dashboard y los comandos reales de
      este repo (con `/api/v1/...`, no los del enunciado).

## Checklist de verificación

- [ ] El golden set tiene su caso de abstención y el loader lo exige: borrar el `case-006` debe romper
      `load_golden_set` (y el test `test_golden_set.py` lo fija).
- [ ] El harness **no** envía `idempotency_key` — y el comentario del por qué sigue en el código.
- [ ] Ninguna clave ni token en ningún fichero versionado: `grep -rn "AI_SERVICE_TOKEN\|ESTIMATE_API_KEY"
      eval/` solo encuentra `os.environ` o documentación, nunca un valor.
- [ ] `record_llm_call` fuera de una petición es no-op: los scripts de `scripts/` y los tests existentes
      no cambian de comportamiento.
- [ ] El acumulador es un **objeto mutable** por contextvar (la justificación de `to_thread` está en el
      docstring) y el test de visibilidad a través de `to_thread` existe.
- [ ] Los hits de caché del wrapper no acumulan tokens (coste 0 real, no contabilidad creativa).
- [ ] El punto ciego de las llamadas que bypassean el wrapper (agente S12 / supervisor S14 si aplica)
      está auditado y documentado en `docs/evaluation.md`.
- [ ] `/health` y `/health/ready` no llaman al modelo (S2/S15-live) **y** quedan fuera del evento de
      métricas — el p95 del dashboard es el de tráfico real, no el de las sondas.
- [ ] `eval/` y `evals/` conviven sin importarse entre sí; ningún fichero de `evals/` se ha tocado.
- [ ] Los valores esperados del golden set derivan de las estadísticas del corpus y cada `notes` cita las
      suyas; si alguien re-ingesta un corpus distinto, los `notes` dicen qué revisar.
- [ ] Ninguna ejecución del harness vive en CI: el job `contract` de la S15 sigue siendo el único que
      toca los workflows, y no hay ningún job nuevo que llame al modelo.
- [ ] La rama es `feature/pre-session-16` y el PR apunta a `main`.

## Documentación de referencia

- Spec de la Sesión 15 (el compose estricto y el perímetro contra el que corre el harness):
  [`sesion-15-containerizacion-microservicios-compose.md`](./sesion-15-containerizacion-microservicios-compose.md)
- Spec de la Sesión 15 (en directo): sondas `/health` vs `/health/ready`, contrato de rutas, límites de
  concurrencia: [`sesion-15-live-despliegue-cicd-concurrencia.md`](./sesion-15-live-despliegue-cicd-concurrencia.md)
- Spec de la Sesión 11 (la abstención como invariante del contrato y las citas verificables):
  [`sesion-11-citacion-verificable-ragas.md`](./sesion-11-citacion-verificable-ragas.md)
- Doc del harness de la S11 (el hermano mayor de `eval/`, y modelo de `docs/evaluation.md`):
  [`../docs/evals-golden-dataset.md`](../docs/evals-golden-dataset.md)
- Python `contextvars` — nota de contexto y `asyncio.to_thread` (la razón del objeto mutable):
  https://docs.python.org/3/library/contextvars.html
- structlog — JSONRenderer vs ConsoleRenderer (lo que el dashboard parsea):
  https://www.structlog.org/en/stable/processors.html

## Nota

**Qué es nuestro (y por qué).** El repo de referencia llega a la S16 con un corpus de ocho sectores y un
contrato de transcripción→estimación; este repo tiene cuatro sectores (finance, ecommerce, healthcare,
industrial), un contrato grounded en días-ingeniero con `confidence` categórica y abstención como
invariante desde la S11. El golden set entero se diseña sobre esas estadísticas — el caso fino es
industrial (n=3) porque es el sector fino de *este* corpus, el caso de borde atraviesa finance+ecommerce
porque son los dos sectores que *este* corpus puede componer, y la abstención es aviónica porque no está
en ninguno de los cuatro. Del enunciado se traduce lo que no encaja a pelo: `points` →
`total_engineer_days`, la `confidence` numérica → la categórica con el invariante `is_coherent_estimate`
como criterio de abstención medido, y `expected_sources_include` → `citation_validity` porque los ids de
chunk de pgvector no son predecibles entre ingestions. Las divergencias documentadas con el enunciado:
el endpoint es `/api/v1/estimate/from-transcript` (no `/v1/estimate`), el timeout es 120 s (no 30: el
pipeline completo hace varias llamadas LLM y el 504 del S9 existe por algo), y el harness añade la capa 2
de auth (`X-API-Key`) que el enunciado no menciona pero el router exige desde la S9.

**Lo que NO hay que hacer.** No envíes `idempotency_key` desde el harness "para que sea reproducible": la
idempotencia (S9) te devolvería la estimación almacenada de la ejecución anterior — la petición parecería
instantánea y gratis, y estarías midiendo la caché, no el modelo. No ajustes los valores esperados del
golden set a lo que el modelo responde para que el informe salga verde: el golden set es la vara, no el
modelo — si falla, o el sistema regresó (se investiga) o la vara estaba mal planteada (se corrige con
criterio del corpus, no con la salida). No cuelues el harness en CI "porque ya está escrito": gasta
tokens en cada commit y el exit code agregado está pensado para un gate deliberado, no automático. No
dejes que `/health` entre en las métricas del dashboard: se llama cada 30 s y convertiría el p95 del
servicio en el p95 de una sonda. Y no instrumentes la observabilidad con algo que pueda romper la
lógica: `record_llm_call` es no-op fuera de petición por diseño — si la instrumentación es la razón por
la que algo falla, es instrumentación mal hecha.

**La trampa de la sesión.** Hay tres, y las tres producen informes que mienten con buena cara. La
primera: la **caché idempotente y la caché del wrapper**. Un harness que envía `idempotency_key` (o que
re-lanza el mismo caso contra una caché CAG caliente) mide latencia de caché y coste cero, y el informe
parece excelente — `within_range_rate` al 100% con `mean_latency_ms` de tres dígitos es la firma de que
no has medido nada. La segunda: el **golden set que se dobla**. La primera vez que un caso falla, la
tentación es mover el `acceptable_range` hasta que el modelo entra — y en ese momento el set deja de
medir la calidad para medir tu paciencia. Los `notes` con las estadísticas del corpus existen para que
cada rango tenga una defensa escrita antes de que el modelo responda. La tercera: el **dashboard sin
sondas filtradas**. Contadas, las sondas son la mayoría absoluta de las filas: la tasa de error parece
cero (las sondas no fallan), la latencia parece la de un healthcheck (porque lo es) y el coste medio se
hunde — un panel sano sobre un sistema enfermo. Las tres se arreglan igual: sabiendo qué se está
midiendo y por qué — que es, exactamente, el punto del ejercicio.
