# Sesión 14 — El flujo de estimación como sistema multi-agente

## Qué se construyó

El "before" de la Sesión 13 — los cinco nodos secuenciales que siguen compilándose
en `build_component_graph` — se reorganiza como una **topología estrella
supervisor/workers**: un supervisor que decide en runtime qué especialista actúa,
cuatro agentes con mínimo privilegio de tools y una puerta humana que pausa por
señal. El grafo live de S13 (`/api/v1/graph/*`) no se toca: este es un camino
nuevo.

- **Paquete** `app/generation/agentic/estimation_supervisor/`:
  - `state.py` — `SupervisorState(EstimationState)`: hereda los reducers de S13
    (`budget_matches`/`errors`/`node_runs` con `operator.add`, `task_hours` con
    `merge_task_hours`) y añade dos acumuladores **keyed** idempotentes ante
    reanudación: `routing_history` y `agent_contributions`.
  - `privilege.py` — la tabla `AGENT_PRIVILEGES`, `PrivilegeViolation`,
    `guarded_dispatch` (envuelve el `dispatch_tool` de S12) y la auditoría
    structlog `agent_action` / `agent_privilege_denied`.
  - `agents.py` — los cuatro especialistas como fábricas de clausuras con
    dependencias inyectadas (sin `app.dependencies` ni `app.generation.rag`):
    `requirements_extractor` (ninguna tool), `budget_searcher` (`search_budgets`),
    `estimate_generator` (`calculate_estimate`), `coherence_validator`
    (`validate_estimate`).
  - `supervisor.py` — el router a mano con `Command[Literal[...]]`, decisión
    estructurada (`SupervisorDecision`) sobre un digest factual del estado, y tres
    frenos deterministas: presupuesto de pasos, guardia de legalidad y fallback.
  - `gate.py` — `review_reasons` (función pura) con los tres disparadores
    configurables y `human_review_gate` con disciplina interrupt-first.
  - `build.py` — la estrella: `START → supervisor`, retornos estáticos
    `agente → supervisor`, salida única `human_review_gate → END`.
  - `render.py` — el `run_text` compartido por endpoint y CLI.
- **Settings** en `app/config.py`: `supervisor_routing_model`,
  `supervisor_max_steps`, `supervisor_confidence_threshold`,
  `supervisor_min_grounded_ratio`, `supervisor_audit_args_preview_chars`.
- **Wiring** en `app/dependencies.py` (`build_supervisor_estimation_graph`) y en
  el lifespan de `app/main.py` (`app.state.supervisor_graph`), compartiendo el
  **mismo** `open_checkpointer()` que S13. Un fallo del supervisor no tumba el
  grafo de S13; solo su endpoint degrada a 503.
- **Endpoints** `app/api/supervisor_estimation.py`: `POST
  /api/v1/supervisor/estimate/from-transcript`, `POST
  /api/v1/supervisor/estimations/{id}/resume`, `GET
  /api/v1/supervisor/estimations/{id}/state`. Thread con namespace `s14:`.
  `status = "awaiting_human_review"` se deriva del snapshot, nunca se almacena.
- **Script** `scripts/run_supervisor_s14.py` con `--memory`, `--stub`,
  `--stub-empty`, `--decision`, `--overrides`, `--pause-only`, `--violate` y
  `--out`.
- **UI** en `cliente-web/`: `supervisorEstimationClient.js`,
  `routes/supervisorEstimations.js`, `views/supervisor-estimations/` con bandeja
  de revisión (aprobar / ajustar / rechazar), traza de enrutado y auditoría.
- **Tests**: `tests/test_supervisor_{state,privilege,agents,routing,gate,graph,endpoint}.py`
  (41 casos, con dobles, sin red ni Postgres) + `cliente-web/test/supervisorEstimations.test.js`
  (7 casos con supertest).

**Qué se reutilizó de S12–S13** (sin reimplementar):

- Las tools de S12 tal cual: `search_budgets`, `calculate_estimate`,
  `validate_estimate` y `dispatch_tool`. No se crea ninguna tool nueva.
- Los prompts y el modelo de costes determinista de
  `estimation_graph/nodes.py` (extracción, clasificación, mediana + contingencia,
  `unbudgeted` a 0 h, emparejado por nombre).
- El `EstimationState` de S13 por herencia, el `AsyncPostgresSaver` y
  `configure_logfire`.
- El patrón `render_run` → `run_text` de S13 y el patrón de UI de
  `graph-estimations`.

**Decisiones propias** (frente al repo de referencia): paquete hermano con
clausuras inyectadas (la referencia auto-cablea `app.dependencies` desde los
agentes); **engineer-hours** de punta a punta; `calculate_estimate` sin alias;
thread con prefijo `s14:` porque el checkpointer se comparte con S13; y
`requirements_extractor` absorbe extracción + clasificación (dos llamadas
estructuradas, cero tools).

## La puerta humana

`coherence_validator` escribe **hechos** (`confidence`, `out_of_range`,
`grounded_components`); `gate.py` posee el **veredicto**. `review_reasons` es una
función pura del estado (sin reloj ni azar, porque `interrupt()` re-ejecuta el nodo
al reanudar) y dispara por:

1. `confidence < supervisor_confidence_threshold` (0.6 por defecto);
2. alguna componente fuera del rango histórico `[min×0.5, max×2]`;
3. ratio de componentes con precedente `< supervisor_min_grounded_ratio` (0.5).

La decisión humana se pliega en el estado: `approve` → `validated`, `adjust` →
fusiona overrides y **re-deriva el total** de los componentes, `reject` → conserva
la estimación **verbatim** y marca `rejected`.

## Ejecución de entrega (real)

Traza offline generada por el script con la clave del `.env` (modelo de enrutado y
extracción `gpt-5-mini`, retrieval `--stub-empty` para reproducir "sin
precedente"):

```bash
uv run python scripts/run_supervisor_s14.py --memory --stub-empty \
    --transcript examples/session-14/sample_transcript_edge_case.txt \
    --decision reject --out examples/session-14/trace_edge_case.txt
```

El flujo se detuvo en la puerta y se reanudó con `reject`. Extracto de
`examples/session-14/trace_edge_case.txt`:

```text
estimation_id : s14-sample_transcript_edge_case
status        : rejected
confidence    : 0.0

ROUTING HISTORY
   1. requirements_extractor [llm] — There is a transcript (1492 chars) but no requirements or components extracted yet...
   2. budget_searcher [llm] — State has transcript, requirements, and 5 classified components but no budget_matches (0/5 covered)...
   3. estimate_generator [llm] — ... estimate_generator is the next step since it requires the budget search output...
   4. coherence_validator [llm] — ... validation has not run; coherence_validator needs the produced estimate...
   5. human_review_gate [llm] — ... an estimate has been produced and validation run — both required outputs are present, so choose finish.

AGENT CONTRIBUTIONS
   1. supervisor · route · tool=— · outcome=ok · 3924 ms — -> requirements_extractor (llm)
   1. requirements_extractor · extract_requirements · tool=— · outcome=ok · 31083 ms — 10 requirements extracted
   1. requirements_extractor · classify_components · tool=— · outcome=ok · 20449 ms — 5 components classified
   2. budget_searcher · search_budgets · tool=search_budgets · outcome=ok · 0 ms — no historical items for 'Policy Backoffice (.NET) (backend)'
   2. budget_searcher · search_budgets · tool=search_budgets · outcome=ok · 0 ms — no historical items for 'Actuarial Engine (Python) (analytics)'
   3. estimate_generator · calculate_estimate · tool=calculate_estimate · outcome=ok · 0 ms — total=0.0h across 5 components
   4. coherence_validator · validate_estimate · tool=validate_estimate · outcome=ok · 0 ms — 6 issue(s) found
   5. human_reviewer · decide · tool=— · outcome=ok · None ms — decision=reject

HUMAN DECISION
  decision: reject
```

La puerta se disparó con dos motivos (salida de consola del mismo run):

```text
=== REVISIÓN HUMANA · la puerta se ha disparado ===
  "gate": "low_confidence_review",
  "reasons": [
    "confidence 0.00 is below the 0.60 threshold",
    "only 0/5 components have any precedent in the historical budgets"
  ],
  "confidence": 0.0,
  "threshold": 0.6
Reanudando con decisión: reject
revisiones humanas reanudadas: 1
```

**Contraste (happy path).** `trace_happy_path.txt` es otra ejecución real offline
(`--stub`) sobre un backend de autenticación con precedente claro. El LLM lo
clasificó en varios componentes; el único sin análogo (Redis) dejó un issue blando,
`confidence = 0.757` quedó **por encima** del umbral y la puerta **no** se disparó
(`revisiones humanas reanudadas: 0`, `status = needs_review`). Las dos trazas
demuestran que la pausa es condicional, no un formulario fijo.

## Persistencia

En la app, el supervisor comparte el `AsyncPostgresSaver` de S13 y persiste por
`thread_id = s14:<estimation_id>`. Dentro de una pausa, el estado vive en las
tablas `checkpoints` / `checkpoint_writes`; el resume obtiene la conexión viva del
pool. (Las trazas offline de esta entrega usan `MemorySaver` para no depender del
Postgres local; con el stack levantado, ejecuta el script sin `--memory` y el
mismo `thread_id` aparece en las tablas del checkpointer.)

## Coste del enrutado

Cada salto del supervisor es una llamada al modelo que **solo decide**: en la
traza del edge case son 5 llamadas de ~4–5 s que no producen trabajo, frente a las
dos del extractor (~31 s y ~20 s) que sí lo producen. Ese es el precio exacto de
cruzar de workflow a agente: pagar enrutado a cambio de que el camino se adapte al
caso. Los frenos (paso máximo, legalidad, fallback) acotan el gasto y garantizan
que el grafo termina incluso con el router caído.

## Nivel 3 — validación de acciones y auditoría

- `guarded_dispatch` comprueba `AGENT_PRIVILEGES` **antes** de ejecutar; una
  llamada fuera de la allowlist se registra como `agent_privilege_denied` (error) y
  como `agent_action outcome=denied`, y **no** llega al `dispatch_tool` real (lo
  blinda `test_supervisor_privilege.py` con un espía).
- Cada acción de agente emite un evento `agent_action` con la misma forma (paso,
  agente, tool, outcome, digest de argumentos, duración), de modo que una ejecución
  se reconstruye desde el log. `scripts/run_supervisor_s14.py --violate` lo
  demuestra con una sonda que provoca una denegación sin matar el run.
