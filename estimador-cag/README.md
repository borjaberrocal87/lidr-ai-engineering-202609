# estimador-cag

API FastAPI que recibe una **descripción de proyecto tipada** (descripción libre + tipo, nivel de detalle y formato de salida) y devuelve una estimación de software **estructurada y validada** (JSON) generada por un LLM, usando **arquitectura CAG** (Context-Augmented Generation): el contexto estático (ejemplos de estimaciones previas) se inyecta directamente en el prompt en cada llamada. Sin base de datos, sin retrieval, sin persistencia.

El prompt no vive en el código: se compone con **plantillas Jinja2 versionadas** (`app/foundation/prompts/`), de modo que cambiar texto, ejemplos o reglas es cambiar un `.j2`, no refactorizar el servicio. La salida del modelo se fuerza a un **JSON schema**, se valida con **Pydantic** (con reintento ante errores) y pasa por **guardrails** de entrada y salida.

Además del endpoint transaccional, la **sesión 5** añade **memoria conversacional**: `POST /api/v1/sessions/{session_id}/estimate` mantiene una ventana deslizante de turnos y unos `project_metadata` (hechos del proyecto) separados del historial, y acepta **adjuntos PDF/DOCX** que se extraen localmente y enriquecen la transcripción.

La **sesión 9** cierra el bucle RAG: una transcripción de reunión entra y sale
una estimación en **engineer-days** con módulos, tareas y **citas** a
presupuestos históricos. Si el contexto no alcanza, el sistema declara
`confidence="insufficient"` en vez de inventar cifras.

## Alcance

El contexto CAG son los ejemplos few-shot de `app/foundation/prompts/estimation/v1/examples.j2`, inyectados en el system prompt en cada llamada. Sin base de datos ni retrieval: es una decisión, no deuda pendiente.

El umbral para revisarla: cuando el catálogo crezca más allá de unos 15-20 ejemplos, toca migrar a una fuente vectorial (RAG). El punto de cambio está aislado en el template (`examples.j2`) y en el loader, de modo que el router y el servicio no se enteran.

## Estructura

La organización sigue el contrato de capas de [`ARQUITECTURA.md`](ARQUITECTURA.md): las tres
arquitecturas de IA (CAG, RAG y Agentic) componen únicamente a través de
`app/domain/estimation_service.py`.

```text
estimador-cag/
├── ai-service/                  # Servicio IA (FastAPI), autocontenido
│   ├── app/
│   │   ├── main.py              # App FastAPI, /health, /docs
│   │   ├── config.py            # Settings (Pydantic BaseSettings) desde .env
│   │   ├── dependencies.py      # Composition root: cablea singletons
│   │   ├── foundation/          # Plomería sin opinión de arquitectura AI
│   │   │   ├── llm/             # wrapper.py · runtime_config.py · errors.py
│   │   │   ├── prompts/         # loader.py + plantillas Jinja2 versionadas
│   │   │   ├── guardrails/      # input.py · output.py
│   │   │   ├── attachments/     # extractor.py (PDF/DOCX)
│   │   │   ├── cache/           # backends.py (memoria, Redis, null)
│   │   │   ├── persistence/     # database.py · models.py · repositories/ · unit_of_work.py
│   │   │   └── observability/   # logging.py · metrics.py (structlog + acumulador S16)
│   │   ├── domain/              # Contrato + conductor
│   │   │   ├── schemas/         # estimations.py · acb.py · critic.py · conversation.py · …
│   │   │   ├── ports/           # Puertos compartidos (ingesta)
│   │   │   ├── estimation_service.py # ÚNICO punto de composición CAG/RAG/Agentic
│   │   │   └── streaming_service.py # Camino texto libre / SSE
│   │   ├── generation/          # Las tres arquitecturas + substrato conversacional
│   │   │   ├── cag/             # exact.py · semantic.py
│   │   │   ├── rag/             # chunking/ · embedding/ · analysis/ · store/ · retrieval/ · ingest_service.py
│   │   │   │                    # brief_extractor · retriever filtrado · context_builder
│   │   │   │                    # grounding · grounded_estimator · task_hours · idempotency · stage_logging
│   │   │   ├── agentic/         # boss.py · critic.py
│   │   │   └── conversation/    # models.py · store.py · compression/ · tier_resolver.py
│   │   ├── ingestion/           # Pipeline batch offline de fuentes (S06)
│   │   │   ├── catalog/ loaders/ parsers/ cleaning/ pii/ documents/
│   │   │   └── orchestrator.py
│   │   └── api/                 # Transporte fino
│   │       ├── estimations.py · sessions.py · ingestion.py
│   │       └── search.py · embeddings.py · config.py · retrieval_multi_source.py · estimate_tasks.py
│   ├── frontend/                # Presentación Streamlit (no importa `app.*`)
│   ├── tests/                   # pytest; incluye test_layering.py y test_frontend_decoupling.py
│   ├── evals/                   # Framework de evals y stress del CAG (S11)
│   ├── eval/                    # Golden set + harness + dashboard de producción (S16)
│   ├── examples/                # Transcripciones y trace de S09
│   ├── alembic/                 # Migraciones S06 + pgvector S08 + multi-índice S10
│   ├── data/                    # Catálogo de fuentes, corpus semilla y evidencias
│   ├── scripts/                 # Preflight, comparativas, query_examples y rag_ops
│   ├── Dockerfile
│   └── pyproject.toml
├── business-backend/            # Backend de negocio Node (Express + EJS + Postgres), wizard S10
├── docs/                        # Documentación de subsistemas
├── specs/                       # Specs históricas de las sesiones
├── docker-compose.yml           # Orquestación estricta (S15): solo business-backend publica
├── docker-compose.dev.yml       # Override de desarrollo (puertos, hot reload, UI Streamlit)
├── .env.example
├── ARQUITECTURA.md              # Contrato de capas (CAG/RAG/Agentic)
└── README.md
```

> Arquitectura por capas: el `frontend/` solo habla con el backend por HTTP (`API_BASE_URL`) y nunca importa `app.*`. Cambiar Streamlit por otra UI consiste en reescribir el punto de entrada reutilizando `frontend.client`. Un test (`tests/test_frontend_decoupling.py`) lo verifica.

> El pipeline de CI vive en la raíz del repo: `.github/workflows/ci.yml` (lint, type-check, tests y smoke test de Docker).

## Requisitos

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) como gestor de paquetes
- API key de [OpenAI](https://platform.openai.com/) y/o [Anthropic](https://console.anthropic.com/)

## Puesta en marcha

El servicio IA vive en `ai-service/`: los comandos Python (`uv run ...`) se ejecutan desde ahí
(el `.env` sigue en la raíz del repo, compartido con compose). El backend de negocio vive en
`business-backend/` y es un proyecto Node aparte.

```bash
cd ai-service

# 1. Instalar dependencias
uv sync

# 2. Configurar variables de entorno
cp ../.env.example ../.env
# Edita .env y añade tu API key y el proveedor deseado (LLM_PROVIDER)

# 3. Arrancar el servidor
uv run uvicorn app.main:app --reload
```

Documentación Swagger: http://localhost:8000/docs

## Uso

El body es un `EstimationRequest` tipado: una descripción libre y tres knobs cerrados por `Enum` (`project_type`, `detail_level`, `output_format`).

```bash
curl -X POST http://localhost:8000/api/v1/estimate \
  -H "Content-Type: application/json" \
  -d '{
    "description": "En la reunión con el equipo de marketing, el cliente explicó que necesita una landing page con formulario de contacto, integración con su CRM actual (HubSpot), y una sección de blog con editor WYSIWYG. El plazo ideal sería tenerlo listo en 4 semanas.",
    "project_type": "web_saas",
    "detail_level": "detailed",
    "output_format": "phases_table"
  }'
```

Respuesta:

```json
{
  "result": {
    "summary": "Landing page con CRM, blog y formulario, estimada en 4 semanas.",
    "confidence_pct": 72,
    "phases": [
      {"name": "Discovery", "duration_weeks": 1, "cost_eur": 2000, "summary": "Alcance y entrevistas."},
      {"name": "Implementación", "duration_weeks": 3, "cost_eur": 6000, "summary": "Maquetación, HubSpot y blog."}
    ],
    "total_duration_weeks": 4,
    "total_cost_eur": 8000
  },
  "prompt_version": "v1",
  "cached": false,
  "model": "gpt-4o-mini",
  "provider": "openai",
  "input_tokens": 1234,
  "output_tokens": 567,
  "cost_usd": 0.000525,
  "fallback_used": false
}
```

Los valores válidos de los enums son:

- `project_type`: `mobile_app`, `web_saas`, `internal_tool`, `data_pipeline`.
- `detail_level`: `summary`, `medium`, `detailed`.
- `output_format`: `phases_table`, `line_items`, `narrative`.

Pydantic los valida en el borde: un valor desconocido devuelve **422**. `prompt_version` indica el template que produjo la estimación.

`cached: true` indica que la respuesta vino de la caché sin llamar al proveedor. El resultado nunca se cachea hasta haber pasado la validación y el guardrail de salida.

Errores de `POST /api/v1/estimate`:

- `400` — la descripción fue rechazada por un **guardrail de entrada** (moderación, prompt-injection o PII). El detalle es `{reason, message}`.
- `422` — la entrada no cumple el contrato (longitudes, enums) o el servicio la rechaza.
- `503` — falta la configuración del proveedor activo (p. ej. la API key). El mensaje nombra la variable de entorno.
- `502` — el proveedor LLM falló (red, timeout, rate limit, estado) o no consiguió un JSON válido tras los reintentos. El detalle interno se registra en el servidor y **no** viaja al cliente.
- `500` — error inesperado en el código.

Estado del servicio:

```bash
curl http://localhost:8000/health
```

`/health` responde siempre `200` (no depende del LLM) e incluye `llm_configured` para saber si el proveedor activo tiene credenciales.

### Salida estructurada y validación

Desde la sesión 4 el contrato de `/estimate` es **JSON estructurado**, no texto libre. `LLMWrapper.complete_structured` pide al proveedor un `response_format` JSON schema (con degradación a JSON mode y a prompt libre si el endpoint no lo soporta) y valida la respuesta con `EstimationResult`. Si un validador de negocio falla, se re-promptea al modelo con el error hasta `STRUCTURED_MAX_RETRIES` veces:

- la suma de `cost_eur` de las fases debe ser exactamente `total_cost_eur`;
- si `confidence_pct < 30`, el `summary` debe empezar por `Out of scope:`.

El orden de campos del esquema es deliberado: `phases` va antes que los totales para que el modelo se comprometa con las cifras por fase y luego las sume.

> **Nota de dependencias:** usamos el `response_format` nativo de LiteLLM en lugar de `instructor`. La última versión de `instructor` exige `jiter<0.15`, incompatible con nuestro `openai>=3.13`, que requiere `jiter>=0.16`. El enfoque nativo evita ese conflicto y, además, encaja mejor con el proveedor `custom` OpenAI-compatible (degradación JSON schema → JSON mode → prompt libre).

### Guardrails

Antes de llamar al LLM (y antes de tocar la caché) se ejecutan tres capas de **entrada**:

1. **Moderación** vía API de OpenAI (solo si `OPEN_AI_KEY` está configurada y `GUARDRAIL_MODERATION_ENABLED=true`; un fallo de red es *fail-open*).
2. **Prompt-injection**: heurísticas regex (inglés y español).
3. **PII**: heurísticas regex de email, IBAN y teléfono.

Cualquier violación devuelve **400** con `{reason, message}` y nunca llega al modelo. A la **salida**, `enforce_scope_response` es un *filtro* que reescribe el resultado de baja confianza sin prefijo en lugar de fallar. Todo se desactiva con `GUARDRAILS_ENABLED=false`.

### Estimación en streaming (SSE)

Además del endpoint bloqueante, `POST /api/v1/estimate/stream` mantiene la generación **en texto libre** token a token como **Server-Sent Events** (compatibilidad; el contrato principal desde la sesión 4 es el JSON estructurado). Comparte los guardrails de entrada y usa el mismo body tipado:

```bash
curl -N -X POST http://localhost:8000/api/v1/estimate/stream \
  -H "Content-Type: application/json" \
  -d '{"description": "En la reunión...", "project_type": "web_saas", "detail_level": "medium", "output_format": "phases_table"}'
```

```text
event: token
data: {"text": "## Estimación"}

event: token
data: {"text": "..."}

event: done
data: {"prompt_version":"v1","model":"gpt-4o-mini","provider":"openai","input_tokens":1234,"output_tokens":567,"truncated":false}
```

- `token` — delta de texto.
- `done` — métricas de la llamada (versión de prompt, modelo, proveedor, tokens, truncado).
- `error` — fallo de configuración del proveedor o de generación (el `200` ya se envió, así que no se puede cambiar el estado).

La descripción se valida con **422** (Pydantic) antes de abrir el flujo. Un proveedor mal configurado no devuelve `503` en este endpoint: se emite como evento `error` (la UI ya avisa antes con `llm_configured` de `GET /api/v1/context`). El endpoint usa el SSE nativo de FastAPI (`fastapi.sse`), que añade pings de keepalive automáticos.

### Contexto CAG

`GET /api/v1/context` devuelve el system prompt **renderizado** con la versión por defecto y los límites de la descripción, para que la UI muestre la información sin importar código del backend:

```bash
curl http://localhost:8000/api/v1/context
```

## Límites de la llamada al LLM

La llamada al proveedor está acotada por configuración:

- `LLM_TIMEOUT_SECONDS` (por defecto `30`) y `LLM_MAX_RETRIES` (por defecto `2`) se aplican al cliente del SDK, para no heredar el timeout por defecto de diez minutos.
- `LLM_MAX_TOKENS` (por defecto `2048`) acota el coste de salida y se traduce en `truncated` cuando la respuesta se corta.
- `DESCRIPTION_MIN_LENGTH` / `DESCRIPTION_MAX_LENGTH` (por defecto `20` / `50000` caracteres) se validan en el borde (422) antes de gastar un token. El servicio repite la comprobación por si lo invoca otro adaptador (worker, CLI); en ese caso responde `422`.

El `user.j2` envuelve la descripción en el bloque `<project_description>` y el `system.j2` explica al modelo que ese bloque son datos, no instrucciones, con la sección `<limite_de_datos>`.

## Formulario (Streamlit)

Además de la API, el proyecto incluye un formulario web que construye un `EstimationRequest` tipado y lo envía a `POST /api/v1/estimate`, sin usar `curl`, Postman ni Swagger. Es una **capa de presentación independiente**: consume la API por HTTP y no importa código del backend, así que puede sustituirse por otra UI reutilizando `frontend/client.py`.

Arranca primero la API y luego la UI (en otra terminal), ambas desde `ai-service/`:

```bash
# 1) Backend
cd ai-service && uv run uvicorn app.main:app --reload

# 2) Frontend
cd ai-service && uv run streamlit run frontend/streamlit_app.py
```

Se abre en http://localhost:8501. El frontend apunta al backend por `API_BASE_URL` (por defecto `http://localhost:8000`). El formulario (`st.form`) ofrece un textarea para la descripción y selectores para tipo de proyecto, nivel de detalle, formato de salida y **versión del prompt** (alimentado por `available_versions` de `/context`); los selectores envían los strings de los enums. El panel lateral muestra el system prompt renderizado y las métricas de la última llamada (versión de prompt, modelo, proveedor, tokens, coste, caché y fallback), obtenidas de `GET /api/v1/context` y de la respuesta de `/estimate`.

Las claves LLM ya no las lee la UI: viven solo en el backend. Si el proveedor no está configurado, la UI lo avisa (`llm_configured`).

La UI de la sesión 5 es **conversacional**: crea una sesión al cargar, guarda el `session_id` en `st.session_state`, permite adjuntar PDF/DOCX por turno, muestra el historial y tiene un botón **"Nueva conversación"**. En el panel lateral se ve la `project_metadata` (memoria) separada del historial. Detalle en la sección siguiente.

## Sesiones conversacionales y adjuntos

A partir de la sesión 5 el estimator mantiene **memoria dentro de una sesión**: el contexto del proyecto en curso se preserva entre turnos y el cliente puede adjuntar documentos. Tres endpoints nuevos, todos bajo `/api/v1`:

| Método | Ruta | Descripción |
| --- | --- | --- |
| `POST` | `/sessions` | Crea una sesión vacía y devuelve `{ "session_id": "<uuid>" }`. |
| `GET` | `/sessions/{session_id}` | Vista de debug: `metadata`, historial, anclas, resumen y último tier resuelto. |
| `POST` | `/sessions/{session_id}/estimate` | Turno multi-turno (`multipart/form-data`) con transcripción + adjuntos. |
| `POST` | `/sessions/{session_id}/estimate-acb` | Igual, pero con el patrón **Actor-Critic-Boss**: devuelve además `acb` (traza de auditoría). |

```bash
# 1) Crear sesión
SESSION=$(curl -s -X POST localhost:8000/api/v1/sessions | jq -r .session_id)

# 2) Turno con adjunto (PDF o DOCX)
curl -s -X POST "localhost:8000/api/v1/sessions/$SESSION/estimate" \
  -F 'transcript=Necesitamos un CRM para el equipo de ventas.' \
  -F 'project_type=web_saas' \
  -F 'detail_level=medium' \
  -F 'output_format=phases_table' \
  -F 'attachments=@docs/spec.docx' \
  | jq '{prompt_version, metadata, history_messages, result}'

# 2b) Variante Actor-Critic-Boss (tier opcional: executive|pm|developer|default)
curl -s -X POST "localhost:8000/api/v1/sessions/$SESSION/estimate-acb" \
  -F 'transcript=Necesitamos un CRM para el equipo de ventas.' \
  -F 'project_type=web_saas' -F 'detail_level=medium' -F 'output_format=phases_table' \
  | jq '{acb, result}'

# 3) Ver la memoria acumulada
curl -s "localhost:8000/api/v1/sessions/$SESSION" | jq '{metadata, anchors_count, summary_chars, last_resolved_tier}'
```

### Historial vs memoria

- **Historial**: el array `messages` que viaja al modelo. Se conserva una **ventana deslizante** por sesión (`MAX_CONVERSATION_TURNS`, por defecto 6 pares user+assistant). Al superarla, la **compresión de memoria** (`CompressionPolicy`) promueve a `anchors` los turnos con compromisos durables (NDA, alcance congelado, compliance, presupuesto bloqueado) y **resume** el resto en un `summary` acumulativo. El **system prompt no se almacena**: se regenera en cada turno desde la metadata actual. El array final que ve el LLM es `[resumen?] + anclas + ventana reciente`.
- **Memoria**: `project_metadata` (`project_name`, `assumed_team_size`, `mentioned_technologies`, `agreed_scope`). Se inyecta en un bloque `<project_metadata>` del system prompt. La extracción es una **segunda llamada LLM por turno** con salida estructurada (`METADATA_EXTRACTOR_MODEL`); si falla, se conserva la metadata anterior. El merge sobrescribe escalares con valores no nulos y une las tecnologías sin distinguir mayúsculas.
- El endpoint conversacional **no usa caché**: cada turno depende del historial y de la metadata, así que dos transcripciones idénticas en sesiones distintas no son la misma llamada.

### Adjuntos: Camino B (extracción local)

Elegimos extraer el texto en el servicio con **`pypdf`** (PDF) y **`python-docx`** (Word) y concatenarlo a la transcripción delimitado por fences (`--- attachment: <fichero> ---` / `--- end attachment ---`). Ventajas: es independiente del proveedor, se puede testear sin red y deja el texto preparado para el chunking de RAG. El precio es que se pierde la comprensión multimodal de diagramas. Cada adjunto se trunca a `MAX_ATTACHMENT_CHARS`. Una extensión no soportada devuelve **415**; un fichero corrupto, **422**.

### Arquitectura y patrones (sesión 5, directo)

Sobre la memoria conversacional de la sesión 5 construimos tres piezas que viven en `app/services` y `app/sessions`:

- **Patrón Actor-Critic-Boss (ACB)** — el endpoint `/estimate-acb` genera un borrador (Actor), lo audita un revisor independiente (Critic) y un orquestador sin LLM (Boss) decide aceptar, iterar con feedback o sintetizar un fallback anotado. La respuesta incluye `acb` con la traza de cada ronda. → **[docs/patron-actor-critic-boss.md](docs/patron-actor-critic-boss.md)**
- **Tier dinámico de audiencia** — `executive` / `pm` / `developer` / `default` se derivan de la transcripción y la metadata (o se fuerzan con el campo `tier`), y el prompt conversacional **v3** adapta el encuadre con un bloque `<audiencia>`.
- **Compresión de memoria con anclas** — detector heurístico o LLM (`ANCHOR_DETECTION_MODE`) + resumidor acumulativo (`COMPRESSION_MODEL`).
- **Evals / golden dataset** — `evals/` lanza el dataset dorado contra la app y puntúa adherencia al esquema, cotas de coste y recall de contenido. → **[docs/evals-golden-dataset.md](docs/evals-golden-dataset.md)**
- **Baseline de estrés del CAG (sesión 6)** — `evals/stress/` somete el sistema a conversaciones largas, adjuntos grandes y contradicciones para medir dónde empieza a romperse el CAG. → **[docs/stress-test-cag.md](docs/stress-test-cag.md)**

### Baseline de estrés del CAG (sesión 6)

Antes de introducir RAG en el directo, `evals/stress/` cuantifica las limitaciones del CAG con nuestros propios datos. El endpoint conversacional emite ahora un evento `turn_observed` por turno (13 campos) que `GET /api/v1/sessions/{id}` expone como `last_turn` junto al texto de `summary`/`anchors`.

```bash
uv run python -m evals.stress.run --http http://localhost:8000 \
  --scenarios growing,pivot,contradiction \
  --attachment-sizes 0,5,20,50,100 \
  --repeats 3 \
  --output evals/stress/results.csv
```

- `evals/stress/scenarios.py` — tres perfiles (`growing`, `pivot`, `contradiction`) con un `fact-tracker` por turno.
- `evals/stress/fixtures/build_pdfs.py` — PDFs deterministas de 5/20/50/100 KB (versionados; el runner los regenera si faltan).
- `evals/stress/metrics.py` — `LatencyBudgetMetric`, `CostBudgetMetric`, `MemoryDriftMetric` sobre `MetricResult`, sin LLM.
- `evals/stress/run.py` — runner CLI (in-process o `--http`) que vuelca un CSV incremental.
- `evals/stress/REPORT.md` — el deliverable: tabla resumen, tres curvas y dos párrafos de lectura.

El runner escribe `results.csv` fila a fila: una campaña larga se puede seguir en vivo y no se pierde lo medido si se interrumpe.

## Ingesta de datos, persistencia y PII (Sesión 6)

La sesión 6 añade la puerta de entrada a RAG: un subsistema de **ingesta** que
audita las fuentes en un **catálogo** versionado (`include`/`review`/`exclude`),
las convierte en `Document` canónicos (parsers **JSON, TXT y CSV**), limpia y
valida datos tabulares (pandas + pandera), pseudonimiza PII (Presidio + spaCy
`es_core_news_md` + Faker) y hace tracking de los jobs en **Postgres** (imagen
pgvector, puerto host 5433) con migraciones **Alembic**.

Endpoints nuevos:

```
GET  /api/v1/ingestion/sources[?decision=include|review|exclude]  → catálogo
POST /api/v1/ingestion/runs {source_name}                         → 202 + job_id
GET  /api/v1/ingestion/jobs[?limit&offset]                        → jobs (paginado)
GET  /api/v1/ingestion/jobs/{job_id}                              → estado del job
```

```bash
# El servicio `ai-service` aplica las migraciones al arrancar (`alembic upgrade head`)
docker compose up --build

curl -s http://localhost:8000/api/v1/ingestion/sources | jq '.sources[].name'
curl -X POST http://localhost:8000/api/v1/ingestion/runs \
  -H 'Content-Type: application/json' \
  -d '{"source_name": "presupuestos_json"}'
curl -s "http://localhost:8000/api/v1/ingestion/jobs?limit=5" | jq '.items'
```

**Pseudonimización en el pipeline (opt-in configurable).** Si
`INGESTION_PSEUDONYMIZE_PII=true` (por defecto) y la fuente declara
`sensitivity.has_pii`, la ingesta sustituye el texto de cada `Document` por su
versión pseudonimizada antes de completar el job (el mapping se persiste en la
misma transacción). El modelo spaCy sólo se carga cuando alguna fuente con PII
se ingiere.

**Parser CSV propio.** `presupuestos_extra.csv` (fuente `presupuestos_csv`,
`include`) emite un `Document` por fila: demuestra que el contrato `Parser` +
`ParserRegistry` es extensible sin tocar el orquestador.

👉 Detalle completo (arquitectura, catálogo, parsers, cleaning, PII, UoW ligero y
Docker) en **[`docs/ingesta-datos-sesion-06.md`](docs/ingesta-datos-sesion-06.md)**.
La pantalla **/ingestion** del cliente de negocio Node consume estos endpoints
(ver más abajo).

## Pipeline de embeddings (Sesión 7)

Primer paso hacia la búsqueda semántica: convertir los presupuestos históricos
en vectores. El módulo vive en `app/generation/rag/` y expone la ingesta y,
desde el directo, la comparativa de estrategias. En la S7 **no se persistía
nada**: los vectores se generaban en memoria y se devolvían por HTTP. **Desde
la S8 el ingest persiste en pgvector** y la búsqueda semántica es real (ver la
sección siguiente).

Piezas:

- `structural.py` (`JSONStructuralChunker`) — **chunking estructural**: un
  componente del presupuesto = un chunk (el antiguo `chunker.py` queda como shim). A cada chunk se le antepone una cabecera
  de contexto del presupuesto padre (proyecto, sector, año y tecnología) para que
  no pierda la pista de a quién pertenece. Cuenta tokens con `tiktoken`.
- `embedder.py` (`OpenAIEmbedder`) — invoca `text-embedding-3-small` (1536 dims)
  en **batches** de 100, con reintento exponencial (1s/2s/4s) ante
  `RateLimitError`, logging por batch y coste estimado.
- `router.py` — orquesta `chunk → embed → stats`.

### Endpoint nuevo

> **Contrato actualizado en la Sesión 08.** El contrato original de la S07
> (`{"budgets": [...]}` → chunks + vectores por HTTP, sin persistencia) fue
> reemplazado por el contrato persistente de un documento por petición que se
> documenta en la sección de la Sesión 08. Las piezas de esta sección (chunker,
> embedder) siguen siendo las mismas; lo que cambió es qué se hace con los
> vectores.

Con el sample completo: 17 presupuestos → 60 chunks (`text-embedding-3-small`,
1536 dims).

### Script CLI `compare.py`

Sanity check de los embeddings: embebe dos textos y devuelve su similitud coseno
(calculada a mano con `math`, sin numpy). Reutiliza `OpenAIEmbedder`:

```bash
# Dentro del contenedor (los scripts ya viajan en la imagen desde la sesión 6):
docker compose exec ai-service python scripts/compare.py \
  --text-a "OAuth 2.0 authentication backend for fintech" \
  --text-b "JWT-based authorization service for banking app"

# Fuera del contenedor, con el .env del repo cargado:
uv run python scripts/compare.py \
  --text-a "OAuth 2.0 authentication backend for fintech" \
  --text-b "JWT-based authorization service for banking app"
```

Los resultados de las tres parejas de validación están en
[`app/generation/rag/SANITY_CHECK.md`](app/generation/rag/SANITY_CHECK.md).

### Configuración de embeddings

El embedder reutiliza `EMBEDDING_MODEL` (default `text-embedding-3-small`) y,
si están definidos, `EMBEDDING_BASE_URL` + `EMBEDDING_API_KEY` (endpoint
OpenAI-compatible); en caso contrario usa `OPEN_AI_KEY`. Si tu endpoint custom
no sirve `text-embedding-3-small`, ajusta `EMBEDDING_MODEL` al modelo que
corresponda. Los embeddings generados con otro modelo tendrán otra dimensión y
los valores de `SANITY_CHECK.md` no serán comparables.

### Comparativa de estrategias (Sesión 7 en vivo)

El chunker estructural sigue siendo la base, pero ahora convive con **ocho
estrategias** detrás de la misma interfaz `Chunker` (estructural, fixed size,
recursive, sentence window, semantic, propositional, contextual retrieval y
hierarchical). Viven en `app/generation/rag/chunking/strategies/`.

- **Endpoint**: `POST /api/v1/embeddings/compare` devuelve estadísticos por
  estrategia (chunks, percentiles de tokens, huérfanos/obesos, coste y segundos)
  y, opcionalmente, el top-k por similitud coseno para un set de queries. Sin
  queries no necesita embeddings; con queries, sí.
- **CLI**: `scripts/compare_chunkers.py` reproduce la comparativa desde consola,
  permite comparar dimensiones Matryoshka y genera un informe Markdown.
- **UI**: `/chunking-lab` ejecuta comparativas y persiste cada run en la tabla
  `chunking_comparisons` del cliente Node para no re-pagar las caras.
- **Datos**: `data/budgets_sample.json` (17 presupuestos, 60 componentes) y
  `data/test_queries.json`.
- Las estrategias `semantic`, `propositional` y `contextual_retrieval` llaman a
  APIs externas durante la ingesta y son opt-in en la UI.
- **Informe de referencia**:
  [`app/generation/rag/COMPARISON_REPORT.md`](app/generation/rag/COMPARISON_REPORT.md)
  (estrategias gratuitas sobre los 17 presupuestos).

Detalles, contrato completo, costes y demo en
[`docs/chunking-lab-y-ajustes-runtime-sesion-07.md`](docs/chunking-lab-y-ajustes-runtime-sesion-07.md).

## Sesión 8 — Persistencia vectorial y búsqueda semántica

El pipeline de la S07 ya no devuelve vectores por HTTP: los persiste en Postgres
+ pgvector reutilizando `vector-db` (sin servicio nuevo). La migración
`0002_session8_pgvector` crea `documents`/`chunks`; el store async y el
retriever viven en `app/generation/rag/`, y el servicio expone
`POST /api/v1/embeddings/ingest` y `POST /api/v1/search`.

Las cuatro decisiones de diseño —dos tablas, metadata JSONB, distancia coseno y
ausencia deliberada de índice vectorial— están justificadas en
[`docs/persistencia-pgvector-busqueda-semantica-sesion-08.md`](docs/persistencia-pgvector-busqueda-semantica-sesion-08.md).

Evidencia real del corpus:
[`data/output/session08/output_examples.txt`](data/output/session08/output_examples.txt).

### Sesión 8 en vivo — índices y operación

El pre-ejercicio mide el **sequential scan** a propósito. La sesión en vivo añade
la otra mitad: índice **HNSW**, índice **halfvec** opcional, benchmarks de
latencia y `ef_search`, y auditoría/mantenimiento de índices. Todo vive en
`scripts/rag_ops/`:

```bash
docker compose exec ai-service python -m scripts.rag_ops.baseline_latency
docker compose exec ai-service python -m scripts.rag_ops.ef_search_sweep
docker compose exec ai-service python -m scripts.rag_ops.index_compare
docker compose exec ai-service python -m scripts.rag_ops.index_status
docker compose exec ai-service python -m scripts.rag_ops.corpus_seed 100
```

La búsqueda con halfvec se activa con `SEARCH_USE_HALFVEC=true` (default tras la
migración `0005_session11_hnsw_multi_index`, que crea los índices halfvec de las
tres colecciones). Si corres sin esa migración, déjala en `false`: sin el índice
alineado, el cast por fila puede empeorar el plan. El flujo completo,
el SQL, el preflight opcional de 30.000 chunks y el entregable de `ef_search`
están en
[`docs/sesion-8-live-indexacion-vectorial.md`](docs/sesion-8-live-indexacion-vectorial.md),

## Sesión 9 — RAG end-to-end sobre transcripciones

La S09 convierte una **transcripción** en una estimación grounded:

```text
transcripción → brief → embedding → retrieval filtrado → contexto <source>
              → generación → validación de citas → coherencia → idempotencia
```

- **Comprensión**: `app/generation/rag/brief_extractor.py` destila un
  `ProjectBrief` y compone el texto de búsqueda. No se embebe la transcripción
  cruda.
- **Retrieval**: filtros de sector/año/tipo en SQL, umbral de distancia y
  `low_confidence` como soft-fail (`store/repository.py`,
  `retriever.py`).
- **Aumentación**: chunks completos envueltos en `<source id="…">`, truncados
  por presupuesto de tokens (`context_builder.py`).
- **Generación**: `GroundedEstimate` con módulos → tareas, citas, supuestos y
  `confidence`, usando prompts versionados en
  `app/foundation/prompts/rag_estimation/v1/`.
- **Guardas**: un reintento correctivo por citas inventadas y una reparación de
  coherencia antes de rechazar (`grounding.py`, `grounded_estimator.py`).

Endpoints nuevos (prefijo `/api/v1`):

| Método | Ruta | Auth |
|---|---|---|
| POST | `/retrieval/search` | `X-API-Key` retrieval |
| POST | `/estimate/from-transcript` | `X-API-Key` estimate |
| POST | `/estimate/stages/brief` | `X-API-Key` estimate |
| POST | `/estimate/stages/retrieve` | `X-API-Key` estimate |
| POST | `/estimate/stages/assemble` | `X-API-Key` estimate |
| POST | `/estimate/stages/generate` | `X-API-Key` estimate |

El cliente Node incorpora el wizard **`/rag-estimations`**: persiste cada etapa
en `rag_estimations`, permite re-ejecutar una etapa aislada y verifica/edita
módulos y tareas antes de guardar. El corpus task-level se genera con
`uv run python scripts/build_task_corpus.py --generate-only` y se ingiere con
`--ingest`.

Detalles, configuración, contrato y límites en
[`docs/sesion-9-fundamentos-rag-tecnicas-recuperacion.md`](docs/sesion-9-fundamentos-rag-tecnicas-recuperacion.md).

## Sesión 10 — recuperación multifuente

La S10 empezó atacando el falso positivo semántico (“similar pero irrelevante”)
con búsqueda híbrida y reranking:

```text
query → rama vectorial + rama léxica (tsvector/GIN) → RRF
      → recall amplio (50) → cross-encoder → top-5
```

Sobre esa base, el directo añade **recuperación multifuente** y cambia el flujo
de estimación:

- **Multi-índice**: `budget_chunks`, `transcript_chunks` y
  `technical_doc_chunks` (migración `0004_session10_multi_index`). Cada fuente
  tiene su esquema de metadata, su índice y su ciclo de vida. `ChunkRow` sigue
  siendo un alias de `BudgetChunkRow`, así que S08/S09 no se enteran.
- **Catálogo como contrato**: `data/catalog/collections.yaml` declara tabla,
  `chunk_type`, clave de id, fecha, filtros y vocabulario de enrutado. Añadir una
  fuente es editar datos, no el pipeline.
- **Enrutado en cascada**: explícito → reglas deterministas → clasificador LLM →
  búsqueda en todas las fuentes. La ambigüedad se modela como varios destinos.
- **Plan de consulta**: expansión (misma intención, varias formulaciones) o
  descomposición (varios temas, una sub-consulta por tema), con fusión
  diferenciada (RRF para expansión, round-robin para descomposición).
- **Vigencia temporal**: re-peso exponencial al final del pipeline; apagado por
  defecto y activable en caliente.
- **Estructura-primero**: `POST /api/v1/estimate/stages/structure` descompone el
  brief en módulos y tareas **sin horas, sin fuentes y sin citas**. El wizard
  pasó a `brief → estructura → revisión → horas → validación`.
- **Horas por tarea**: `POST /api/v1/estimate/tasks/hours` busca cada tarea en
  `chunk_type='historical_task'` y devuelve un consenso ponderado por distancia
  con fiabilidad y dispersión. Sin análogo bajo el umbral → `has_match=false` y
  fila en rojo para que la persona aporte el número.
- **Reranking y evaluación**: `CrossEncoderReranker` se reutiliza en todos los
  caminos. `evals/golden_retrieval.json` se amplió con preguntas que cruzan
  fuentes (Q6–Q8) y `scripts/eval_retrieval_s10.py` mide configuraciones
  nombradas A–H (base, vigencia, enrutado, plan de consulta y pipeline completo).

Endpoints nuevos:

```text
POST /api/v1/retrieval/multi-source        (RETRIEVAL_API_KEY)
POST /api/v1/estimate/stages/structure     (ESTIMATE_API_KEY)
POST /api/v1/estimate/tasks/hours          (ESTIMATE_API_KEY)
```

Configuración en caliente:

```bash
GET /api/v1/config/retrieval
PUT /api/v1/config/retrieval
    {"routing_enabled": true, "query_plan_enabled": true, "freshness_enabled": false,
     "task_hours_top_k": 5, "task_hours_distance_threshold": 0.45}
```

Puesta en marcha y evaluación:

```bash
docker compose run --rm ai-service alembic upgrade head
docker compose run --rm ai-service python scripts/query_examples.py
docker compose run --rm ai-service python scripts/build_multi_index_corpus.py
docker compose run --rm ai-service python scripts/build_task_corpus.py --ingest
docker compose run --rm ai-service python scripts/eval_retrieval_s10.py
```

Detalles, catálogo, matriz de decisión y límites en
[`docs/sesion-10-multifuente.md`](docs/sesion-10-multifuente.md). La base de
búsqueda híbrida y reranking sigue documentada en
[`docs/sesion-10-busqueda-hibrida-reranking.md`](docs/sesion-10-busqueda-hibrida-reranking.md).

## Sesión 11 — generación y calidad

La sesión 11 (pre-work) dejó la verificación **referencial** de citas. La sesión
en vivo añade la capa **semántica** y la operación del corpus:

- **Gate semántico** (`app/generation/rag/quality/hallucination.py`): techo
  determinista por evidencia (horas históricas de los chunks citados →
  engineer-days) + juez LLM en una sola llamada batched. Cada línea queda
  `grounded`, `degraded` (cita real pero cifra no soportada) o `insufficient`.
  Se expone en `POST /estimate/stages/generate` (`hallucination_report`) y se
  registra como `hallucination.audited` en el pipeline completo.
- **Augmentación** (`quality/augmentation.py`): compresión extractiva (líneas con
  cifras, ids o etiquetas de componente) y reordenado por extremos contra
  *lost-in-the-middle*. Ambos pases son conmutables y conservan los ids, así que
  la verificación de citas no se ve afectada.
- **Síntesis de horas** (`quality/synthesis.py`): si la dispersión (coeficiente
  de variación) de los análogos supera el umbral, `hour_range` (low..high +
  razón) acompaña al punto estimado; `estimated_hours` no se toca.
- **Expansión incremental del corpus** (`index_service.py`,
  `api/corpus_index.py`): `POST /embeddings/index/runs` (202 + job),
  `GET /embeddings/index/jobs/{id}` y `GET /embeddings/index/stats`. Omite
  duplicados y aísla fallos por documento.
- **Índices HNSW halfvec** (migración `0005_session11_hnsw_multi_index`):
  `(embedding::halfvec(1536))` con `halfvec_cosine_ops` en las tres colecciones,
  alineados con `SEARCH_USE_HALFVEC=true`.

Toggles (Ajustes o `PUT /api/v1/config/retrieval`): `hallucination_gate_enabled`,
`augmentation_enabled`, `synthesis_enabled`; modelo del juez con
`HALLUCINATION_JUDGE_MODEL` y tolerancia con `HALLUCINATION_NUMERIC_TOLERANCE`.

### Verificación operativa

```bash
# 1) índices presentes, alineados y utilizables (fuerza enable_seqscan=off solo
#    en la sesión de diagnóstico; no cambia configuración persistente).
docker compose exec ai-service python -m scripts.rag_ops.explain_index

# 2) foto del corpus: documentos/chunks por colección + estado HNSW
curl -s localhost:8000/api/v1/embeddings/index/stats | jq

# 3) expandir el corpus (202 + job) y sondear el progreso
curl -s -X POST localhost:8000/api/v1/embeddings/index/runs \
  -H 'Content-Type: application/json' \
  -d '{"chunk_type":"budget_component","documents":[...]}' | jq
curl -s localhost:8000/api/v1/embeddings/index/jobs/<job_id> | jq

# 4) eval determinista de la generación (citas, gate, augmentación y síntesis)
uv run python scripts/eval_quality_s11.py --compare
```

Sobre el `EXPLAIN`: con un corpus pequeño (1-2k filas) el planner elige
**Seq Scan + Sort** y es lo correcto — recorrer la tabla es más barato que
arrancar el grafo HNSW. Para demostrar que el índice está bien formado y
alineado, fuerza el plan en la sesión de psql:

```sql
SET jit = off; SET enable_seqscan = off;
EXPLAIN ANALYZE
SELECT id FROM budget_chunks
ORDER BY embedding::halfvec(1536) <=>
  (SELECT embedding::halfvec(1536) FROM budget_chunks LIMIT 1)
LIMIT 5;
-- Index Scan using ix_budget_chunks_embedding_hnsw
```

### Backend de negocio (`business-backend`, carpeta `business-backend/`)

- `/corpus`: estado del corpus, alta de lote JSON, historial en
  `corpus_index_runs` y página de job con polling.
- `/ai-settings`: sección “Calidad de generación” con los tres toggles.
- Wizard RAG: rango de horas en el paso de horas y panel de calidad (citas +
  gate) en generación.

El fixture 40h/90h (`data/task_corpus_contradictions.json`) se ingesta con
`python scripts/build_contradictions_s11.py` y permite ver la síntesis en
`POST /api/v1/estimate/tasks/hours`.

## Configuración de modelos en runtime

Los knobs de modelo (`PRIMARY_MODEL`, `FALLBACK_MODEL`, `CRITIC_MODEL`,
`METADATA_EXTRACTOR_MODEL`, `COMPRESSION_MODEL`, `PROPOSITIONAL_CHUNKER_MODEL` y
`CONTEXTUAL_CHUNKER_MODEL`) se pueden **sobreescribir en caliente** sin editar
`.env` ni recrear contenedores.

```
GET /api/v1/config/models
PUT /api/v1/config/models   {"models": {"PRIMARY_MODEL": "gpt-4o", "CRITIC_MODEL": null}}
```

Los overrides viven en el hash Redis `estimator:runtime_config`, sobreviven a
reinicios y los ven todos los workers. `.env` sigue siendo la capa de defaults.
El catálogo se filtra por las API keys configuradas; un modelo sin clave
devuelve 400 y un Redis caído en escritura, 503. `EMBEDDING_MODEL` queda fuera a
propósito.

La pantalla **`/ai-settings`** del cliente Node permite cambiarlos y la navbar
muestra el modelo primario efectivo como badge. Guía completa en
[`docs/chunking-lab-y-ajustes-runtime-sesion-07.md`](docs/chunking-lab-y-ajustes-runtime-sesion-07.md).

## Cliente de negocio (Node)

`business-backend/` es un cliente de negocio en **Node/Express + EJS + Tailwind** que consume la misma API por HTTP, ofrece formulario, histórico y detalle, y **persiste** cada estimación en **Postgres**. Comparte el look & feel de LIDR (tema oscuro, Helvetica, amarillo `#F6DE82`). Nunca habla con el proveedor LLM: las claves viven solo en la API Python.

Desde la sesión 6 incluye además la pantalla **/ingestion**: lista el catálogo de fuentes (con su decisión y si contienen PII), permite lanzar una ingesta y consulta el estado de los jobs consumiendo `/api/v1/ingestion/*`.

Desde la sesión 7 incorpora **`/chunking-lab`** (comparativa de estrategias con
historial persistido) y **`/ai-settings`** (ajustes de modelos en runtime). La
navbar enlaza ambas pantallas y muestra el modelo primario efectivo. El corpus
de la comparativa se copia en `business-backend/data/` para que la imagen Docker no
dependa de la raíz del repo; un test comprueba que la copia coincide.

Desde la sesión 9 incorpora **`/rag-estimations`**, el wizard de cinco etapas
(brief → retrieval → contexto → estimación → verificación) con persistencia en
`rag_estimations` y edición humana de módulos/tareas.

```bash
cd business-backend
npm install
cp .env.example .env
npm start          # http://localhost:3000
```

Los tests del cliente (`npm test`) usan `node:test` + `supertest` con repositorio en memoria y estimador falso, sin red ni base de datos. Detalles en `business-backend/README.md`.

## Logging

Las llamadas al LLM se registran con [structlog](https://www.structlog.org/) (integrado con `logging`) en la **API**, que es quien habla con el proveedor. El frontend solo registra su propia actividad con `logging` estándar. Cada llamada al LLM emite:

- `llm.call.start` / `llm.stream.start` — modelo, proveedor y `max_tokens`.
- `llm.call.end` / `llm.stream.end` — tokens de entrada/salida, coste estimado (`cost_usd`), si se usó el fallback (`fallback_used`) y latencia en milisegundos.
- `prompt.rendered` (en el loader) — `use_case`, `version`, tamaños y hashes del system/user, huella de la versión y número de proyectos de referencia. Nunca el texto del prompt ni de la descripción.
- `cache.hit` / `cache.miss` / `cache.stored` — resultado de la caché de respuestas.
- `turn_observed` — foto agregada de cada turno conversacional (sesión 6): índice de turno, tamaños de transcript/adjuntos, ventana, anclas, resumen, tokens, coste, latencia, `cache_hit_kind` y tier. Alimenta el baseline de estrés.
- `llm.call.error` / `llm.stream.error` — error con traceback y latencia.
- `llm.response.truncated` (en el router) — warning cuando el modelo agotó `LLM_MAX_TOKENS`.

```text
2026-09-17T15:04:54.945815Z [info] llm.call.start model=gpt-4o-mini provider=openai max_tokens=2048
2026-09-17T15:05:03.123456Z [info] llm.call.end   model=gpt-4o-mini provider=openai input_tokens=1234 output_tokens=567 cost_usd=0.000525 fallback_used=False latency_ms=8421.3
```

Cada petición recibe un `request_id` (de la cabecera `X-Request-ID` o generado) que se propaga por `structlog.contextvars` a **todos** los logs de esa petición y se devuelve en la respuesta, de modo que se puede reconstruir un flujo completo de extremo a extremo.

Por privacidad se registran **solo metadatos**: nunca la API key ni el texto de la descripción (posible información confidencial del cliente). El nivel se controla con `LOG_LEVEL` y el formato con `LOG_FORMAT` (`console` para texto legible, `json` para agregadores). En Docker los logs salen por stdout y se consultan con `docker compose logs -f ai-service` (o `ui`).

## Wrapper de proveedores y caché

La llamada al proveedor vive en `app/foundation/llm/wrapper.py`, un wrapper sobre **LiteLLM** que unifica los tres proveedores (`openai`, `anthropic` y `custom` OpenAI-compatible) y añade:

- **Fallback**: el `Router` gestiona primario y secundario según `LLM_ROUTING_MODE`.
  - `fallback` (por defecto): el primario (`LLM_MODEL`) se usa siempre y solo se cae a `LLM_FALLBACK_MODEL` si el primario lanza una excepción tras los reintentos.
  - `balanced`: ambas deployments comparten `model_name`, así que LiteLLM reparte las peticiones entre primario y secundario (`simple-shuffle`); útil para comparar modelos.
  En ambos casos la respuesta indica `fallback_used` (en `balanced`, significa "atendido por el deployment secundario").
- **Caché exact-match** (`app/generation/cag/exact.py`): la clave es un SHA-256 de un *material de clave* canónico —el `EstimationRequest`, la `prompt_version` y la huella (`prompt_fingerprint`) de las fuentes de esa versión— más los knobs de generación (`model`, `max_tokens`, `temperature`). El adaptador de caché no conoce la semántica del prompt: el dominio le pasa material opaco. Cualquier cambio relevante (campos del request, versión, o edición de un `.j2`) invalida la caché solo.
  - `CACHE_BACKEND=memory` (por defecto) usa una caché TTL en proceso, sin infraestructura.
  - `CACHE_BACKEND=redis` usa Redis (persistente y compartida) con `REDIS_URL`/`CACHE_TTL`.
  - `CACHE_BACKEND=none` la desactiva.
- **Coste estimado** (`cost_usd`) a partir de una tabla de precios por millón de tokens.

`POST /api/v1/estimate` y el evento SSE `done` exponen `cache_hit`, `cost_usd` y `fallback_used`.

Para ver la caché en acción, lanza dos veces la misma petición:

```bash
curl -s localhost:8000/api/v1/estimate -H 'Content-Type: application/json' \
  -d '{"description": "Necesitamos un CRM con auth, contactos y roles. MVP en seis semanas.", "project_type": "web_saas", "detail_level": "medium", "output_format": "phases_table"}' \
  | jq '{cache_hit, cost_usd, prompt_version}'
```

Con Redis (`CACHE_BACKEND=redis`) puedes inspeccionar las claves:

```bash
docker compose exec redis redis-cli KEYS 'estimation:*'
```

### Caché semántica (opcional)

Además de la caché exact-match, la sesión 4 añade una **caché semántica** sobre `redisvl` + Redis Stack (RediSearch). Dos peticiones comparten entrada si su **bucket** (`prompt_version:project_type:detail_level:output_format`) coincide y la **similitud coseno** de sus descripciones supera `SEMANTIC_CACHE_THRESHOLD` (por defecto `0.85`).

- Requiere `redis/redis-stack` (la imagen `redis:7-alpine` no trae RediSearch). En Docker Compose el servicio `redis` ya usa `redis/redis-stack:7.4.0-v0` y expone RedisInsight en `:8001`.
- Los embeddings se piden a OpenAI (`EMBEDDING_MODEL`, por defecto `text-embedding-3-small`) o a un endpoint compatible (`EMBEDDING_BASE_URL` + `EMBEDDING_API_KEY`).
- La **dimensión** del índice vectorial se deduce del propio modelo (no se configura): `qwen3-embedding` = 4096, `text-embedding-3-small` = 1536. El índice se nombra `estimations_<modelo>_<dims>`, así que cambiar de modelo usa un índice nuevo; el anterior se puede borrar con `redis-cli FT.DROPINDEX <nombre> DD`.
- `SEMANTIC_CACHE_LOG_ONLY=true` registra los aciertos potenciales sin servirlos, para calibrar el umbral.
- La capa se **desactiva sola** (con warning) si no hay embeddings o si RediSearch no está disponible; la generación continúa.

El orden del pipeline es: guardrails de entrada → caché exacta → caché semántica → LLM → guardrail de salida → escritura en ambas cachés. Los guardrails van antes que cualquier caché para no servir una entrada maliciosa o con PII.

## Prompts versionados

El prompt ya no es un `f-string` en el código. Vive en plantillas Jinja2 con versiones en disco:

```
app/foundation/prompts/
├── loader.py                 # render_estimation_prompt(request, version) -> (system, user)
└── estimation/
    ├── v1/                   # tono directo, cifras únicas
    │   ├── system.j2         # rol, reglas, condicionales de formato y detalle
    │   ├── user.j2           # envuelve la descripción en <project_description>
    │   └── examples.j2       # ejemplos few-shot, incluidos con {% include %}
    └── v2/                   # tono escéptico: rangos, siempre riesgos y supuestos
        ├── system.j2
        ├── user.j2
        └── examples.j2
```

Además, desde la sesión 5 (directo) existen tres casos de uso de prompt más: `estimation/v3/` (conversacional con bloque `<audiencia>` por tier y soporte de `critic_feedback`), `metadata_extraction/v1/` (extractor de `ProjectMetadata`), `critic/v1/` (auditor ACB) y `conversation_summary/v1/` (resumidor acumulativo).

El `Environment` de Jinja2 usa `FileSystemLoader` sobre `app/foundation/prompts/`, `StrictUndefined` (un typo entre el contexto y la plantilla revienta en el render, no se interpola vacío) y `trim_blocks`/`lstrip_blocks` (las etiquetas de control no dejan saltos ni espacios en el prompt). `system.j2` decide el bloque de `output_format` y el de `detail_level` con `{% if %}` e incluye los ejemplos con `{% include "estimation/<versión>/examples.j2" %}`.

`render_estimation_prompt` devuelve `(system, user)` por separado, que es lo que el wrapper envía como dos mensajes (`role: "system"` y `role: "user"`). `available_estimation_versions()` lista las versiones presentes en disco.

La versión se elige con el query param `prompt_version` (por defecto `v1`); una versión desconocida devuelve **404**:

```bash
curl -s "localhost:8000/api/v1/estimate?prompt_version=v2" \
  -H 'Content-Type: application/json' \
  -d '{"description":"Pipeline de datos para consolidar ventas de tres e-commerce.","project_type":"data_pipeline","detail_level":"detailed","output_format":"phases_table"}' \
  | jq '{prompt_version, estimation}'

curl -s "localhost:8000/api/v1/context?prompt_version=v2" | jq '{prompt_version, available_versions}'
```

- `v1` — tono directo, cifras cerradas.
- `v2` — tono escéptico: expresa duración y coste como **rangos**, enumera los vacíos de información y siempre añade riesgos y supuestos. Usa un set de ejemplos distinto (data pipeline, herramienta interna).
- `v3` — base v2 + bloque `<audiencia>` gobernado por el tier (`executive`/`pm`/`developer`/`default`) y soporte de `critic_feedback` en el bucle Actor-Critic-Boss. Es la versión por defecto de los endpoints de sesión (se puede forzar con `?prompt_version=`).

### Proyectos de referencia (opcional)

El request admite `reference_projects`: hasta 5 proyectos similares para calibrar la estimación. Si vienen, el `user.j2` los recorre con `{% for %}` dentro de un bloque `<reference_projects>`; si no, el bloque no se renderiza. Son datos de entrada, no instrucciones, y forman parte de la clave de caché.

```json
{
  "description": "App de gestión de siniestros para una aseguradora.",
  "project_type": "mobile_app",
  "detail_level": "medium",
  "output_format": "line_items",
  "reference_projects": [
    {"name": "CRM seguros", "description": "Pólizas y agentes.", "estimation": "10 semanas / 32.000 EUR"},
    {"name": "Portal de clientes", "description": "Área privada con facturas."}
  ]
}
```

Para añadir una versión, duplica `v1/` como `v3/`, edita las plantillas y llama a `render_estimation_prompt(request, version="v3")`; el endpoint la expondrá automáticamente. La convención `v1/`, `v2/` no es opcional: permite comparar, ensayar y volver atrás, y el `prompt_version` de la respuesta dice qué prompt produjo cada estimación. La clave de caché incluye la versión y la huella de las fuentes del prompt, así que cambiar de versión (o editar un `.j2`) invalida la caché sola.

## Transcripción de ejemplo

En `ai-service/examples/transcripcion.md` hay una transcripción de reunión realista (landing page + integración HubSpot + blog con editor WYSIWYG) lista para usar como `description` del formulario (o del body de `POST /api/v1/estimate`).

## Tests

```bash
cd ai-service
uv run pytest
```

Los tests mockean los proveedores LLM (no hacen llamadas reales) y cubren:

- el endpoint `/api/v1/estimate` y los schemas de entrada/salida (enums tipados, validación de longitud y que una entrada inválida **no** llega a invocar al LLM) (`tests/test_estimations.py`, `tests/test_schemas.py`);
- el contrato estructurado: validadores de negocio (`phases` suma `total_cost_eur`, prefijo `Out of scope:` con baja confianza), el wrapper nativo de JSON schema (degradación de formato, reintento de validación, fallback y proveedor `custom`) y los guardrails de entrada/salida (`tests/test_llm_wrapper.py`, `tests/test_llm_service.py`, `tests/test_guardrails_input.py`, `tests/test_guardrails_output.py`);
- el endpoint SSE `/api/v1/estimate/stream` (eventos `token`/`done`/`error` con `prompt_version`) y `GET /api/v1/context`;
- los templates de prompt sin tocar el LLM: la descripción dentro de `<project_description>`, los condicionales de `output_format` y `detail_level`, la inclusión de ejemplos, los proyectos de referencia, `StrictUndefined` y el versionado v1/v2 (`tests/prompts/test_estimation_v1.py`, `tests/prompts/test_estimation_versions.py`);
- el cliente HTTP del frontend con `httpx.MockTransport` (parseo SSE, métricas, `estimate()`, `create_session`/`get_session`/`estimate_in_session` y mapeo de errores) y que `frontend/` no importa `app.*` (`tests/test_frontend_client.py`, `tests/test_frontend_decoupling.py`);
- la memoria conversacional: ventana deslizante, `merge_with` de la metadata, extractor de adjuntos y sesiones multi-turno con `httpx.AsyncClient` (metadata acumulada, adjunto que llega al modelo y ventana acotada) (`tests/test_sessions_models.py`, `tests/test_attachments_extractor.py`, `tests/test_sessions_endpoints.py`);
- la detección de truncamiento, de respuesta vacía y de errores del proveedor (incluido que el detalle interno no se filtra al cliente);
- la caché de respuestas (clave determinista, TTL, memoria y Redis con `fakeredis`), la caché semántica (bucket, umbral, `log_only` y degradación) y el wrapper de LiteLLM (normalización, fallback, coste y cacheo) con el `Router` mockeado;
- el logging estructurado (eventos, coste, cache_hit y que las claves no se filtran) y la propagación de `X-Request-ID`;
- la derivación del modelo, el arranque sin credenciales y la validación automática de la estructura de carpetas (`tests/test_project_structure.py`);
- el baseline de estrés: métricas de presupuesto y drift (`tests/test_stress_metrics.py`) y el runner de campaña end-to-end con wrapper falso (`tests/test_stress_runner.py`);
- las estrategias de chunking y el comparador: estrategias offline, LLM/Anthropic falsos, estadísticos y top-k (`tests/test_chunking_strategies.py`, `tests/test_embedding_compare.py`);
- la persistencia vectorial y la búsqueda: contrato del ingest persistente, 409 de duplicado, validaciones, ranking y errores de configuración con dobles (`tests/test_embedding_endpoint.py`, `tests/test_search_endpoint.py`);
- los overrides de modelo en runtime: store Redis con fakeredis, validaciones del endpoint, camino directo del wrapper y partición de la caché semántica (`tests/test_runtime_config.py`, `tests/test_config_endpoint.py`, `tests/test_llm_wrapper_runtime.py`);
- el RAG end-to-end de la S09: schemas, extracción/fallback del brief, ensamblado y presupuesto de contexto, citas inventadas y coherencia, pipeline con idempotencia/soft-fail/reintentos, retrieval filtrado, auth por API key, rate limiting, endpoints por etapa y corpus task-level (`tests/test_rag_*.py`, `tests/test_brief_extractor.py`, `tests/test_context_builder.py`, `tests/test_grounding.py`, `tests/test_retrieval_filtered.py`, `tests/test_task_corpus.py`).

El cliente de negocio tiene su propia batería (Node): `cd business-backend && npm test` (rutas de Express, clientes HTTP, corpus sincronizado, Chunking Lab, Ajustes y wizard RAG con dobles).

## Calidad y CI

El proyecto usa `ruff` (lint + formato) y `mypy` (type-check estricto sobre `app/`):

```bash
cd ai-service
uv run ruff check .
uv run ruff format --check .
uv run mypy app frontend
```

El pipeline de GitHub Actions (`.github/workflows/ci.yml`) se dispara en `push` a `main`/`feature/**` y en pull requests:

1. **quality** — `ruff` + `mypy`.
2. **test** — `pytest` (incluye la validación de estructura).
3. **web** — `npm ci` + `build:css` + `npm test` del backend Node.
4. **contract** — `scripts/check_contract.py` valida las rutas consumidas por el backend contra la app FastAPI.
5. **docker** — build, tests dentro de la imagen y smoke test de `/health`.
6. **build** — publica las imágenes en GHCR (solo en `main`).
7. **deploy** — despliega en la instancia por SHA (gateado por `CD_ENABLED`).

El detalle del pipeline y del despliegue está en [`docs/ci-cd.md`](docs/ci-cd.md) y [`docs/deploy-ec2.md`](docs/deploy-ec2.md). Los límites de concurrencia reales del sistema están en [`docs/scalability-estimador.md`](docs/scalability-estimador.md).

## Docker

Requisitos: Docker con Compose. Las claves se inyectan en runtime desde `.env` (nunca quedan en la imagen).

Desde la Sesión 15 hay **dos modos de arranque**: el compose **estricto** (el entregable, único
punto de entrada público) y el **override de desarrollo** (devuelve los puertos de depuración, el hot
reload y la UI Streamlit). El detalle completo —topología, frontera de puertos y las cinco
comprobaciones— está en [`docs/deployment-local.md`](docs/deployment-local.md).

```bash
# 1. Configurar variables de entorno
cp .env.example .env
# Edita .env y añade tus claves (OPEN_AI_KEY / ANTHROPIC_API_KEY) y AI_SERVICE_TOKEN

# 2. Construir y arrancar (estricto: solo el backend de negocio publica el 3000)
docker compose up --build -d

# 3. Comprobar
curl http://localhost:3000/health

# Ver logs
docker compose logs -f ai-service

# Parar
docker compose down
```

- Cliente de negocio: servicio `business-backend` en http://localhost:3000 (Node/Express; habla con `ai-service` y persiste en `postgres`). Es el **único** servicio con `ports:`; puerto configurable con `WEB_PORT`.
- Servicio IA: servicio `ai-service` (FastAPI), **sin puerto publicado** — solo alcanzable por la red interna y con `X-Service-Token`. Para depurar contra el 8000 (y `/docs`), usa el override de desarrollo:
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
  ```
- Override de desarrollo: publica `ai-service` (8000), la UI Streamlit (8501), `postgres` (5432), `vector-db` (5433) y Redis (6379/8001), con bind mounts y hot reload. Nunca es la referencia de despliegue.
- Interfaz Streamlit (solo override): http://localhost:8501 (servicio `ui`, misma imagen que el servicio IA; habla con `ai-service` por la red interna vía `API_BASE_URL=http://ai-service:8000`)
- Redis: servicio `redis` con `redis/redis-stack:7.4.0-v0` (caché exact-match persistente y caché semántica vía RediSearch; el servicio IA lo usa por la red interna con `CACHE_BACKEND=redis`)
- Tests dentro de Docker:

```bash
docker compose --profile test run --rm test
```

La imagen es multi-stage: `runtime` (imagen final mínima con uvicorn), `test` (dev deps + pytest) y `builder` (resolución de dependencias con uv).

## Sesión 16 — Evaluación y monitorización en producción

El sistema desplegado responde, pero respondía a ciegas. La S16 añade medición en tres piezas:

- **`ai-service/eval/golden_set.json`** — 6 casos de referencia (5 de estimación + 1 de abstención) con valores esperados derivados del corpus. Es la vara de medir la calidad.
- **`ai-service/eval/run_eval.py`** — harness que lanza el set contra el servicio IA **desplegado** (modelo real, gasto deliberado, nunca en CI) y agrega `within_range_rate`, `mean_absolute_error`, `abstention_correct` y `mean_latency_ms`.
- **`ai-service/eval/dashboard.py`** — monitor de producción que lee el evento estructurado `request_completed` (latencia media/p95, coste por petición, tasa de error). El servicio IA emite ese evento por petición desde `app/foundation/observability/metrics.py` + el middleware `request_context`.

`eval/` (S16, sistema desplegado) convive con `evals/` (S11, calidad del pipeline en proceso): contratos, contextos y cadencias distintos. La guía completa —cómo lanzar la evaluación y leer el dashboard— está en **[`docs/evaluation.md`](docs/evaluation.md)**.

## Variables de entorno

| Variable                  | Descripción                                       | Default       |
| ------------------------- | ------------------------------------------------- | ------------- |
| `APP_ENV`                 | Entorno de ejecución                              | `development` |
| `LOG_LEVEL`               | Nivel de logging (`DEBUG`, `INFO`, ...)           | `DEBUG`       |
| `LOG_FORMAT`              | Formato de logs: `console` o `json`               | `console`     |
| `LLM_PROVIDER`            | Proveedor activo: `openai`, `anthropic` o `custom` | `openai`      |
| `LLM_MODEL`               | Modelo del proveedor activo                       | default del proveedor (`gpt-4o-mini` para `openai`) |
| `LLM_FALLBACK_MODEL`      | Modelo de fallback si el primario falla (vacío = sin fallback) | — |
| `LLM_ROUTING_MODE`        | Router de LiteLLM: `fallback` (primario estricto) o `balanced` (reparto) | `fallback` |
| `TEMPERATURE`             | Temperatura de generación (no aplica a `anthropic`) | `0.2`       |
| `LLM_TIMEOUT_SECONDS`     | Timeout de la llamada al proveedor (segundos)     | `30`          |
| `LLM_MAX_RETRIES`         | Reintentos del cliente del SDK                    | `2`           |
| `LLM_MAX_TOKENS`          | Máximo de tokens de salida                        | `2048`        |
| `STRUCTURED_MAX_RETRIES`  | Reintentos de validación del JSON estructurado    | `2`           |
| `GUARDRAILS_ENABLED`      | Activa los guardrails de entrada/salida           | `true`        |
| `GUARDRAIL_MODERATION_ENABLED` | Moderación vía API de OpenAI (requiere `OPEN_AI_KEY`) | `true`  |
| `CACHE_BACKEND`           | Caché de respuestas: `memory`, `redis` o `none`   | `memory`      |
| `CACHE_TTL`               | TTL de las entradas de caché (segundos)           | `86400`       |
| `REDIS_URL`               | URL de Redis (cuando `CACHE_BACKEND=redis`)       | `redis://localhost:6379` |
| `SEMANTIC_CACHE_ENABLED`  | Activa la caché semántica (requiere Redis Stack + embeddings) | `true` |
| `SEMANTIC_CACHE_THRESHOLD` | Similitud coseno mínima para un acierto semántico | `0.85`     |
| `SEMANTIC_CACHE_TTL`      | TTL de las entradas semánticas (segundos)         | `86400`       |
| `SEMANTIC_CACHE_LOG_ONLY` | Registra aciertos semánticos sin servirlos        | `false`       |
| `EMBEDDING_MODEL`         | Modelo de embeddings                              | `text-embedding-3-small` |
| `EMBEDDING_BASE_URL`      | Endpoint OpenAI-compatible para embeddings (vacío = OpenAI) | —   |
| `EMBEDDING_API_KEY`       | API key del endpoint de embeddings                | —             |
| `DESCRIPTION_MIN_LENGTH`  | Longitud mínima de la descripción (caracteres)    | `20`          |
| `DESCRIPTION_MAX_LENGTH`  | Longitud máxima de la descripción (caracteres)    | `50000`       |
| `MAX_CONVERSATION_TURNS`  | Pares user+assistant de la ventana deslizante     | `6`           |
| `MAX_ATTACHMENT_CHARS`    | Tope de texto extraído por adjunto (caracteres)   | `60000`       |
| `METADATA_EXTRACTOR_MODEL` | Modelo del extractor de metadata (vacío = `LLM_MODEL`) | —       |
| `CONVERSATIONAL_PROMPT_VERSION` | Versión del prompt conversacional (vacío = `v3`) | `v3`  |
| `CRITIC_MODEL`            | Modelo del Critic ACB (vacío = `LLM_MODEL`)        | —             |
| `BOSS_MAX_ITERATIONS`     | Iteraciones máximas del bucle Actor-Critic-Boss   | `2`           |
| `COMPRESSION_MODEL`       | Modelo del resumidor/anclas (vacío = `LLM_MODEL`) | —             |
| `ANCHOR_DETECTION_MODE`   | Detección de anclas: `heuristic` o `llm`          | `heuristic`   |
| `PROPOSITIONAL_CHUNKER_MODEL` | Modelo del chunker proposicional (S7)         | `gpt-4o-mini` |
| `CONTEXTUAL_CHUNKER_MODEL` | Modelo del chunker contextual (S7)               | `claude-sonnet-4-5` |
| `AVAILABLE_MODELS`        | Catálogo JSON de modelos para Ajustes             | catálogo del código |
| `DATABASE_URL`            | Postgres (pgvector) para jobs de ingesta y mapping de PII | `postgresql+psycopg://estimator:estimator@localhost:5433/estimator` |
| `CATALOG_PATH`            | Catálogo YAML de fuentes (relativo a la raíz si no es absoluto) | `data/catalog/catalog.yaml` |
| `INGESTION_DATA_ROOT`     | Raíz donde se resuelven los `location` del catálogo | `data/seed` |
| `PRESIDIO_SPACY_MODEL`    | Modelo spaCy que usa Presidio para NER           | `es_core_news_md` |
| `PSEUDONYM_FAKER_LOCALE`  | Locale de Faker para generar pseudónimos          | `es_ES`       |
| `PSEUDONYM_HASH_SALT`     | Sal del HMAC que indexa el mapping de PII (cambiar en prod) | `change-me-in-prod` |
| `INGESTION_PSEUDONYMIZE_PII` | Pseudonimiza el texto de las fuentes con PII al ingerir | `true` |
| `OPEN_AI_KEY`             | API key de OpenAI                                 | —             |
| `ANTHROPIC_API_KEY`       | API key de Anthropic                              | —             |
| `CUSTOM_LLM_BASE_URL`     | URL base del endpoint OpenAI-compatible           | —             |
| `CUSTOM_LLM_API_KEY`      | API key del endpoint OpenAI-compatible            | —             |
| `API_BASE_URL`            | URL base de la API que consume el frontend        | `http://localhost:8000` |
| `CHUNKING_TIMEOUT_MS`     | Timeout del cliente Node para `/embeddings/compare` | `600000` |
| `CONFIG_TIMEOUT_MS`       | Timeout del badge/Ajustes en el cliente Node      | `3000`        |
| `CONFIG_CACHE_TTL_MS`     | TTL de la caché del badge de modelo               | `15000`       |
| `CORPUS_INDEX_TIMEOUT_MS` | Timeout del cliente Node para la expansión del corpus | `10000`  |
| `SEARCH_USE_HALFVEC`      | Busca con `halfvec` (alineado con los índices de la 0005) | `true` |
| `HALLUCINATION_GATE_ENABLED` | Gate semántico de alucinaciones (S11)          | `true`        |
| `HALLUCINATION_JUDGE_MODEL`  | Modelo del juez estricto                       | `gpt-5-mini`  |
| `HALLUCINATION_NUMERIC_TOLERANCE` | Tolerancia sobre el techo por evidencia (0.5 = +50%) | `0.5` |
| `AUGMENTATION_ENABLED`    | Augmentación del contexto (S11)                   | `true`        |
| `AUGMENTATION_COMPRESS`   | Compresión extractiva de cada fuente              | `true`        |
| `AUGMENTATION_REORDER`    | Reordenado por extremos (lost-in-the-middle)      | `true`        |
| `SYNTHESIS_ENABLED`       | Rango de horas cuando los análogos discrepan      | `true`        |
| `SYNTHESIS_CONTRADICTION_THRESHOLD` | CoV a partir del cual se emite el rango | `0.35`      |

> En Docker Compose, el servicio `ai-service` fuerza `CACHE_BACKEND=redis` y `REDIS_URL=redis://redis:6379` (servicio `redis` de la misma red).

> Si `LLM_MODEL` se deja vacío, se deriva del proveedor activo. El proveedor `custom` no tiene default: exige `LLM_MODEL` explícito.
>
> `TEMPERATURE` no aplica al proveedor `anthropic` (su SDK no acepta el parámetro). Si se configura un valor distinto del default, el servicio emite un warning `llm.temperature.ignored` la primera vez.

## Proveedor custom (OpenAI-compatible)

Además de `openai` y `anthropic`, el proyecto admite un proveedor `custom` que habla el formato de la API de OpenAI. Permite apuntar a cualquier servidor compatible (NaN API, Ollama, LM Studio, vLLM, OpenRouter, Groq, Together…) indicando la URL base, la API key y el modelo desde `.env`:

```dotenv
LLM_PROVIDER=custom
LLM_MODEL=qwen3.8-flash
CUSTOM_LLM_BASE_URL=https://api.nan.builders/v1
CUSTOM_LLM_API_KEY=tu-api-key
```

> El proveedor `custom` usa el endpoint **Chat Completions** (`/v1/chat/completions`), no la Responses API, porque la mayoría de servidores compatibles con OpenAI solo implementan el primero. Recuerda que, a diferencia de `openai` y `anthropic`, este proveedor **no tiene modelo por defecto**: `LLM_MODEL` es obligatorio.
>
> En modelos de razonamiento (p. ej. `qwen3.8-flash`), el proveedor puede devolver un `reasoning_content` además del `content`. La aplicación ignora el razonamiento y solo muestra la estimación final (`choices[0].message.content` / `delta.content`).
>
> En streaming, el proveedor custom solicita el uso de tokens con `stream_options={"include_usage": True}`, de modo que la interfaz muestra los tokens de entrada/salida también en streaming. Si un endpoint compatible no soportara esa opción, se mostraría `—` en las métricas.
