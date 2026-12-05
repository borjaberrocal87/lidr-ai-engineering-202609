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

## Cómo funciona, pieza a pieza

Piensa en el flujo como un equipo de trabajo: un **coordinador** (supervisor),
cuatro **especialistas** (agentes), una **pizarra compartida** (estado), un
**guardia de seguridad** (privilegios), un **revisor humano** (gate) y el **plano
de montaje** (`build.py`). Todos los ficheros viven en
`app/generation/agentic/estimation_supervisor/`.

```text
            START
              │
              ▼
       ┌─▶ supervisor ──Command(goto)──┬──▶ requirements_extractor ──┐
       │                               ├──▶ budget_searcher ─────────┤
       │                               ├──▶ estimate_generator ──────┤
       └──────── vuelta estática ──────┼──▶ coherence_validator ─────┘
                                       │
                                       └──▶ human_review_gate ──▶ END
```

### 1. La pizarra — `state.py`

`SupervisorState` es el estado compartido: todos leen y escriben ahí, no se pasan
mensajes entre agentes. Hereda de `EstimationState` (S13) — `transcript`,
`requirements`, `components`, `budget_matches`, `estimate`, `errors`… — y añade
dos cuadernos que solo crecen:

- `routing_history`: una fila por decisión del supervisor (a quién, por qué y
  **quién decidió**: `llm`, `fallback` o `limit`).
- `agent_contributions`: una fila por acción auditable (llamada al modelo, a una
  tool, o una tool **denegada**).

Los reducers `merge_routing_history` y `merge_agent_contributions` son
**idempotentes**: como `interrupt()` re-ejecuta el nodo al reanudar, la misma fila
se fusiona en lugar de duplicarse.

### 2. El guardia — `privilege.py`

Define quién puede tocar qué:

| Agente | Tools permitidas |
|---|---|
| `supervisor` | ninguna (solo enruta) |
| `requirements_extractor` | ninguna (solo el modelo) |
| `budget_searcher` | `search_budgets` |
| `estimate_generator` | `calculate_estimate` |
| `coherence_validator` | `validate_estimate` |

- `AGENT_PRIVILEGES` es la norma; `assert_allowed` lanza `PrivilegeViolation` si
  alguien intenta algo fuera de su lista.
- `guarded_dispatch` es el **único camino** para ejecutar una tool: comprueba la
  tabla **antes**, delega en el `dispatch_tool` de S12 y registra el intento. Una
  denegación **no rompe el run**: devuelve `outcome="denied"` y queda en el log
  (`agent_privilege_denied`) y en la pizarra.

### 3. Los especialistas — `agents.py`

Cada uno es una función pura `estado → actualización parcial`, con sus
dependencias inyectadas (no importan `app.dependencies`).

- **`make_requirements_extractor`**: lee la transcripción y hace **dos llamadas**
  al modelo (requisitos y componentes). **Cero tools**. Absorbe los antiguos
  “extraer” y “clasificar” porque ambos son puro razonamiento.
- **`make_budget_searcher`**: por cada componente llama a `search_budgets` (vía
  `guarded_dispatch`) y devuelve los `budget_matches` nuevos. Un fallo puntual es
  blando: va a `errors` y sigue.
- **`make_estimate_generator`**: consolida componentes + referencias con
  `calculate_estimate`; es determinista (mediana + contingencia, sin análogo →
  `unbudgeted` a 0 h).
- **`make_coherence_validator`**: ejecuta `validate_estimate` y escribe los
  **hechos** de la señal (`confidence`, `out_of_range`, `grounded_components`).
  **No decide** si hay pausa.

Cada agente deja su rastro en `agent_contributions` y un `NodeRun` para el
timeline.

### 4. El coordinador — `supervisor.py`

Es el nodo que **decide quién actúa** en runtime (`make_supervisor`). En cada
pasada:

1. **Resumen factual** (`_summarise`): cuántos requisitos/componentes/matches hay,
   si hay estimación y quién ya actuó. **No** pasa la transcripción entera: para
   enrutar solo hace falta saber qué existe, no qué dice.
2. **Decisión del modelo**: `complete_structured` devuelve `SupervisorDecision`
   (un `Literal`: uno de los cuatro agentes o `finish`).
3. **Tres frenos deterministas**:
   - **Presupuesto de pasos** (`supervisor_max_steps`): evita bucles infinitos y
     limita gasto.
   - **Guardia de legalidad** (`_is_legal`): rechaza un agente cuyas entradas no
     existen o al que ya se despachó. “¿Actuó?” se mira en `routing_history`, no
     en si su salida está llena: una búsqueda sin resultados dejaría
     `budget_matches` vacío y un check por salida enrutaría en bucle.
   - **Fallback** (`_fallback_next`): si el modelo falla o elige algo ilegal,
     sigue la escalera canónica `extractor → buscador → generador → validador →
     puerta`. Así el grafo **termina aunque el LLM del router esté caído**.
4. **Devuelve `Command(goto=...)`** y apunta en `routing_history` a quién, por qué
   y con qué `source`.

### 5. El revisor humano — `gate.py`

- `review_reasons` es una **función pura** que dice si hay que parar. Los tres
  disparadores (confianza baja, estimación fuera de rango, poco precedente) se
  detallan en la sección siguiente.
- `human_review_gate`: si **no** hay motivos, sigue sola y fija `status`
  (`validated`/`needs_review`). Si hay motivos, llama a `interrupt()` **antes de
  escribir nada** (al reanudar el nodo se re-ejecuta; escribir antes duplicaría
  efectos) y deja la ejecución pausada en el checkpoint.
- `_apply_decision` pliega la decisión humana: `approve` → `validated`; `adjust` →
  fusiona los cambios y **recalcula el total** desde los componentes; `reject` →
  `rejected` y conserva la estimación **tal cual** (es evidencia).

Reparto clave: el validador escribe **hechos**; la puerta posee el **veredicto**.

### 6. El plano — `build.py`

`build_supervisor_graph` ensambla la **estrella**:

- `START → supervisor`.
- El supervisor salta a los agentes con `Command` (aristas **dinámicas**, no
  dibujadas de antemano).
- Cada agente vuelve al supervisor con una arista **estática**.
- `human_review_gate → END`: **una sola salida**, tanto si pausó como si no.
- El `checkpointer` es obligatorio para poder pausar y reanudar.

### Flujo mental en una frase

El **supervisor** mira la **pizarra**, elige al **especialista** legal que puede
avanzar, el **guardia** le deja usar solo su **tool**, y cuando el **validador**
deja los hechos en la pizarra, la **puerta** decide si eso lo firma una
**persona**. Todo queda escrito en `routing_history` y `agent_contributions` para
poder reconstruirlo después.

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
