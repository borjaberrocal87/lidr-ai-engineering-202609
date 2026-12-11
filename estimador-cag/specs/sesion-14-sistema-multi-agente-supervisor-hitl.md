# Spec — Proyecto 8: El flujo de estimación como sistema multi-agente: supervisor, privilegio de tools e intervención humana (Sesión 14)

## Objetivo

En la Sesión 13 construiste un grafo LangGraph de cinco nodos secuenciales — extracción, clasificación,
búsqueda de presupuestos, generación y validación — y en el directo lo reorganizaste como un pipeline de
agentes especializados con handovers, fan-out con la Send API y dos gates humanos **incondicionales**:
pausan siempre, en puntos fijos, le pese a quien le pese a la evidencia. Funciona, el contrato hacia el
backend de negocio está blindado y el checkpointer sobre Postgres hace posible pausar y reanudar.

Esta sesión cambia una sola cosa, pero la cambia de raíz: **quién es dueño del control de flujo**. En el
grafo de S13 el orden lo escribiste tú en `build.py` en tiempo de autoría; aquí un **supervisor** lee el
estado en runtime y decide qué especialista actúa a continuación. Y como un router con opiniones puede
equivocarse — o ponerse en bucle — lo rodeas de frenos deterministas que hacen cada decisión visible,
legal y acotada.

La pregunta que la sesión responde no es "¿cómo se hace un sistema multi-agente?" sino "¿qué se compra
con él y qué se paga?". Lo que se compra: prompts pequeños con una responsabilidad cada uno, un espacio
de tools de una sola opción por agente (mínimo privilegio estructural, no prometido) y rutas que se
adaptan al caso en vez de un árbol de decisión escrito a mano. Lo que se paga: enrutado (llamadas al
modelo que solo deciden), no-determinismo en el camino y una superficie de fallo mayor. El ejercicio
está diseñado para que veas las dos caras en la traza.

Al terminar tendrás:

- Un paquete `app/generation/agentic/estimation_supervisor/` hermano de `estimation_agent/` (S12) y
  `estimation_graph/` (S13): `state.py` (el `SupervisorState` que **hereda** del `EstimationState` de
  S13, con dos acumuladores *keyed* nuevos), `schemas.py`, `supervisor.py` (el router construido a mano
  con `Command`, sin `create_supervisor`), `agents.py` (los cuatro especialistas como funciones puras),
  `gate.py` (la puerta humana por señal), `privilege.py` (la tabla de privilegios y el dispatch
  guardado), `build.py` (la estrella) y `render.py` (el `run_text`).
- Una topología **estrella**: `START → supervisor`, el supervisor despachando por `Command(goto=...)` a
  `requirements_extractor`, `budget_searcher`, `estimate_generator` o `coherence_validator`, cada
  especialista devolviendo el control al supervisor por edge estático, y una única salida:
  `human_review_gate → END`.
- **Mínimo privilegio obligatorio**: una tabla declarativa `AGENT_PRIVILEGES` y un `guarded_dispatch`
  que comprueba la tabla **antes** de ejecutar y registra cada intento (permitido o denegado). El
  extractor no toca ninguna tool de negocio; el supervisor, ninguna.
- **Human-in-the-loop por señal**: la puerta no pausa siempre — pausa cuando la estimación no es
  fiable (confianza por debajo del umbral, estimación fuera del rango histórico o transcripción sin
  precedente en presupuestos), persiste en el checkpoint con `interrupt()` y se reanuda con la decisión
  de una persona plegada en el estado.
- Tres endpoints: `POST /api/v1/supervisor/estimate/from-transcript` (arranca; devuelve
  `status = "awaiting_human_review"` si la puerta se disparó), `POST
  /api/v1/supervisor/estimations/{estimation_id}/resume` (reanuda con aprobar/ajustar/rechazar) y
  `GET /api/v1/supervisor/estimations/{estimation_id}/state` (recupera el snapshot de una pausa
  antigua). El contrato hacia el backend de negocio no cambia: transcripción dentro, estimación con su
  `status` fuera; lo único nuevo que el cliente debe entender es que una ejecución puede pausarse.
- Un script CLI (`scripts/run_supervisor_s14.py`), una UI en `business-backend/` con la bandeja de revisión
  (aprobar / ajustar / rechazar) y `docs/sesion-14-sistema-multi-agente.md` con la traza real de una
  ejecución que pasa por la pausa y se reanuda.

> **Alcance estricto.** Esta sesión no toca el grafo live de S13 (que ya es un pipeline multi-agente
> con gates propios, servido por `/api/v1/graph/estimate/from-transcript`), ni el bucle manual de S12,
> ni el pipeline RAG. El flujo supervisor es un camino **nuevo** que reorganiza el "before" de S13 —
> el grafo de cinco nodos conservado como `build_component_graph` — repartiendo las tools de S12 entre
> especialistas. Tampoco hay competición entre agentes, ni herramientas nuevas, ni infraestructura
> nueva (ver "Lo que NO toca todavía").

## Reconciliación con el repo

El punto de partida es `main` con la Sesión 13 cerrada en su forma final: grafo live multi-agente
(`classifier/structure/gates/hours/analysis/proposal`), el "before" de cinco nodos compilado por
`build_component_graph`, checkpointer `AsyncPostgresSaver` sobre el Postgres del proyecto, Logfire
tolerante y UI de trazas. El repo de referencia (`LIDR-academy-temp/ai-engineering`, rama `session_14`)
sirve de **guía de alcance**, no de plantilla: de él se toman la forma del supervisor a mano con sus
tres frenos, la disciplina interrupt-first de la puerta y la tabla de privilegios con dispatch
guardado. Su estructura (`app/domain/graph/supervisor/`), sus unidades y su UI Rails no se copian. Todo
lo que sigue se diseña sobre los contratos y convenciones de este repo.

**Decisiones estructurales propias:**

- **El flujo vive en `app/generation/agentic/estimation_supervisor/`**, hermano de `estimation_agent/`
  y `estimation_graph/`. La referencia lo anida dentro del paquete del grafo (`domain/graph/
  supervisor/`), pero aquí conviven dos topologías distintas sobre el mismo estado base y mezclarlas
  en un paquete haría imposible saber qué cablea qué. La progresión del repo se lee de izquierda a
  derecha: S12 el bucle, S13 el grafo, S14 el supervisor.
- **Los agentes y el supervisor son fábricas de clausuras**, no módulos que importan el composition
  root. La referencia incumple algo que aquí está prohibido: sus agentes llaman a
  `get_llm_wrapper()` dentro del cuerpo del nodo. `tests/test_layering.py` solo permite ese import en
  `app/dependencies.py` y los puentes; el supervisor lo respeta sin pedir excepciones nuevas:
  `make_budget_searcher(backend)`, `make_supervisor(llm_wrapper, ...)` reciben todo inyectado y el
  wiring vive en `app/dependencies.py` y en el lifespan de `app/main.py`. Mismo patrón que
  `runner.py` en S12 y `build.py` en S13.
- **El flujo reorganizado es el "before" de S13, no el grafo live.** El enunciado nombra cuatro
  especialistas sobre las tools de S12 (`search_budgets`, `calculate_estimate`, `validate_estimate`).
  El grafo live de S13 ya resolvió su propia evolución (fan-out, gates fijos, análisis de fiabilidad);
  reorganizarlo de nuevo sería reescribirlo. El "before" — los cinco nodos secuenciales compilados
  por `build_component_graph` — es exactamente el grafo lineal que la sesión pide convertir, y sigue
  en el repo como referencia viva. El supervisor lo reorganiza **importando** sus nodos y prompts,
  no copiándolos.
- **`requirements_extractor` absorbe extracción y clasificación.** Los dos nodos LLM del "before" son
  razonamiento puro sobre texto, sin retrieval: partirlos en dos agentes compraría coordinación y
  nada más. El extractor hace dos llamadas a `complete_structured` (requisitos, luego componentes) y
  no sostiene ninguna tool — su fila vacía en la tabla de privilegios es el punto de la fila, no un
  descuido.
- **Unidades: engineer-hours, otra vez.** La referencia divide entre 8 y trabaja en engineer-days;
  S12 y S13 fijaron horas y esta sesión hereda la decisión. El `calculate_estimate` de S12 se usa
  **tal cual** (mediana de referencias × contingencia, sin referencias → `unbudgeted` a 0 h): no hay
  alias ni tercera implementación. El supervisor despacha la misma tool que el bucle de S12 despachaba
  — eso es "repartir las tools", no crearlas.
- **El estado hereda, no se redeclara.** `SupervisorState(EstimationState)` — la lectura literal de
  "estado tipado extendido desde el de la S13". La herencia de `TypedDict` arrastra los reducers del
  padre (`budget_matches`, `errors`, `node_runs` con `operator.add`; `task_hours` con
  `merge_task_hours`) al canal del hijo. El coste, dicho en crudo: los canales live de S13
  (`structure`, `gate1_decision`, `analysis_report`, ...) viajan de gratis y quedan vacíos en el
  snapshot; son `total=False`, ningún nodo de S14 los escribe y la respuesta HTTP proyecta solo lo
  que le importa. Más barato que duplicar seis definiciones más dos anotaciones.
- **Dos acumuladores nuevos, *keyed* y no `operator.add`.** `routing_history` (una fila por decisión
  del supervisor: a quién, por qué, y si la elección del modelo sobrevivió a los frenos) y
  `agent_contributions` (una fila por acción: llamada al modelo, llamada a tool, o llamada DENEGADA).
  Son keyed por el mismo argumento que `merge_task_hours` en el directo de S13: `interrupt()`
  **re-ejecuta** el nodo interrumpido al reanudar, y una traza con concat plano crecería una fila
  fantasma en cada pausa humana. La clave de una contribución incluye el digest de los argumentos
  porque un agente llama legítimamente a su tool varias veces en un paso (`budget_searcher` busca
  una vez por componente); sin el digest, la segunda búsqueda reemplazaría a la primera.
- **El supervisor tiene tres frenos deterministas**, y los tres son necesarios porque la topología es
  cíclica: **presupuesto de pasos** (`supervisor_max_steps`) — el techo duro a bucles y gasto —,
  **guardia de legalidad** (rechaza un objetivo cuyas entradas aún no existen o cuya salida ya está)
  y **fallback determinista** (la escalera de dependencias canónica cuando el modelo falla, devuelve
  un objetivo ilegal o no está disponible). El grafo termina correctamente con el LLM del router
  muerto — que es también lo que mantiene los tests sin red.
- **La decisión del supervisor es salida estructurada**, no texto libre: `SupervisorDecision` con
  `next_agent` como `Literal` y `reason` de una línea, por `LLMWrapper.complete_structured` con
  `model_override=settings.supervisor_routing_model` (por defecto `gpt-5-mini`: decidir es barato).
  Lo que el router lee no es la transcripción ni un historial de mensajes: es un **digest compacto y
  factual** del estado (cuántos requisitos, cuántos componentes, cuántos matches cubriendo cuántos
  componentes, si hay estimación, quién ya actuó). Es la decisión explícita de la sesión sobre la
  pérdida de contexto en las transiciones, tomada donde más duele: en el enrutado.
- **Namespace de thread: `s14:{estimation_id}`.** El supervisor comparte el `AsyncPostgresSaver` —
  y por tanto la tabla `checkpoints` — con el grafo de S13. Sin prefijo, el mismo `estimation_id`
  enviado a `/graph` y a `/supervisor` intercalaría dos estados incompatibles en un hilo, y LangGraph
  intentaría reanudar un estado de S14 en la topología de S13 sin quejarse.
- **Privilegio obligatorio, auditoría Nivel 3.** La tabla `AGENT_PRIVILEGES` y `guarded_dispatch`
  (que envuelve el `dispatch_tool` de S12, no lo reemplaza) son parte del Nivel 1: "cada agente solo
  ve sus tools" deja de ser una frase cuando algo lo aplica. La auditoría completa — eventos
  `agent_action` con structlog de forma que una ejecución se reconstruya desde el log, denegaciones a
  nivel error con `agent_privilege_denied` — es el Nivel 3 del enunciado y queda especificado pero
  opcional.
- **La puerta humana es por señal y la señal es configurable.** `coherence_validator` escribe
  **hechos** (`confidence`, `out_of_range`, `grounded_components`); `gate.py` posee el **veredicto**
  (`review_reasons`, función pura del estado). Ese reparto es lo que permite mover el umbral por
  configuración — o añadir un cuarto disparador — sin tocar el validador. Tres disparadores, los del
  enunciado: confianza por debajo de `supervisor_confidence_threshold`, estimación fuera del rango
  que sus referencias implican, o ratio de componentes con precedente por debajo de
  `supervisor_min_grounded_ratio`.
- **Configuración en `app/config.py`** con nuestro snake_case: `supervisor_routing_model`,
  `supervisor_max_steps`, `supervisor_confidence_threshold`, `supervisor_min_grounded_ratio`,
  `supervisor_audit_args_preview_chars`.
- **El grafo del supervisor se compila una vez por arranque**, en el lifespan de `app/main.py`
  (reutilizando el `open_checkpointer()` de S13), y vive en `app.state.supervisor_graph`. Si el
  arranque no pudo construirlo, los endpoints responden 503. No se compila por petición.
- **`awaiting_human_review` se deriva, nunca se almacena.** Mientras la ejecución está pausada el run
  está genuinamente a medias dentro del nodo de la puerta; escribir el status en el estado **antes**
  del `interrupt()` rompería la disciplina interrupt-first de la que depende la reanudación. El
  endpoint lo deriva del snapshot (`next` poblado + interrupts presentes) y la puerta solo escribe
  cuando ya tiene la decisión humana en la mano.
- **Material de la sesión en `examples/session-14/`**: una transcripción *edge case* diseñada para
  disparar la puerta (integración sin precedente histórico) y una *happy path* que la atraviesa sin
  pararse — la pausa es condicional y las dos trazas lo demuestran. El script es
  `scripts/run_supervisor_s14.py` (convención `_sNN`) y los tests son planos
  `tests/test_supervisor_*.py`, con dobles, sin red ni Postgres.

**Material tomado del repo de referencia:** nada de código. La arquitectura de frenos del supervisor,
la disciplina interrupt-first de la puerta y la forma de la tabla de privilegios — ideas, todas
reescritas sobre los contratos de este repo (fábricas de clausuras, horas, thread prefijado).

**Lo que se escribe propio** (y por qué no vale copiarlo de la referencia): todo — estado heredado con
reducers keyed, supervisor con digest factual, agentes con inyección, puerta por señal con
configuración propia, privilegios sobre el dispatch de S12, endpoints con namespace, script, UI, tests
y el documento con **nuestra** traza real.

### Piezas que se reutilizan

- `app/generation/agentic/estimation_graph/state.py` — `EstimationState` y sus formas (`Component`,
  `BudgetMatch`, `NodeRun`): el supervisor hereda de aquí. La idea del reducer keyed ya vivía en
  `merge_task_hours` (directo S13); los dos acumuladores nuevos la replican.
- `app/generation/agentic/estimation_graph/nodes.py` — los cinco nodos del "before" y sus prompts:
  `requirements_extractor` importa `_EXTRACT_SYSTEM_PROMPT` / `_CLASSIFY_SYSTEM_PROMPT` y las
  mecánicas de extracción/clasificación; el generador y el validador reutilizan las funciones puras
  de abajo. Mismo paquete `agentic`: el import entre hermanos internos está permitido.
- `app/generation/agentic/estimation_agent/tools.py` — `search_budgets`, `calculate_estimate`,
  `validate_estimate` y `dispatch_tool` (más `BudgetSearchBackend` y los schemas Pydantic de
  argumentos): las tools que se reparten, sin tocar una línea. `guarded_dispatch` las envuelve.
- `app/dependencies.py` — `make_budget_search_backend(...)` de S12 (el único punto donde el
  supervisor toca el retrieval de S9–S10) y `get_llm_wrapper()` para el router y el extractor.
- `app/foundation/llm/` — `LLMWrapper.complete_structured`: el mismo camino de salida estructurada
  del repo, ahora también para la decisión de enrutado.
- `app/generation/agentic/estimation_graph/checkpointer.py` — `open_checkpointer()` y
  `saver_conninfo()` tal cual: el supervisor comparte el checkpointer (y sus tablas) con S13. Ni una
  línea nueva de infraestructura.
- `app/generation/agentic/estimation_graph/observability.py` — `configure_logfire` ya está; los nodos
  nuevos solo abren sus spans (`agent: <name>`, `supervisor: route`, `gate: human_review`) bajo el
  patrón de S13.
- `app/generation/agentic/estimation_graph/render.py` — el patrón `render_run` → `run_text` que la UI
  pinta y descarga; el supervisor tiene el suyo con la misma filosofía.
- `examples/session-12/offline_budget_stub.py` — el stub offline de recuperación: el modo `--stub`
  del script lo reutiliza.
- `business-backend/src/graphEstimationClient.js` + `routes/graphEstimations.js` + `views/
  graph-estimations/` — patrón exacto que replica la UI del supervisor, **ampliado** con la bandeja
  de revisión (el flujo resume que no existía en S13).

## Requisitos para el ejercicio

- Proyecto de la Sesión 13 en verde:

  ```bash
  uv run pytest
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy app frontend
  ```

- **Sin dependencias nuevas**: `langgraph`, `langgraph-checkpoint-postgres`, `logfire` y `structlog`
  ya entraron en S13. `Command` e `interrupt` viven en `langgraph.types`. Esta sesión no toca el
  `pyproject.toml`.

- Stack levantado desde `estimador-cag/`:

  ```bash
  docker compose up -d --build
  curl -s http://localhost:8000/health | jq
  ```

- Corpus ingerido de forma idempotente (el `budget_searcher` busca sobre `budget_component` y
  `historical_task`):

  ```bash
  docker compose run --rm ai-service python scripts/query_examples.py
  docker compose run --rm ai-service python scripts/build_task_corpus.py --ingest
  ```

- Clave de OpenAI en `.env` (`OPEN_AI_KEY`): sin clave no hay ni extracción ni enrutado por modelo —
  pero fíjate en que el grafo **sigue terminando** por el fallback determinista; esa degradación es
  parte del diseño y la comprobarás en los tests.

- Opcional para la entrega: `LOGFIRE_TOKEN` en `.env`. Sin él todo funciona y la traza vive en
  `routing_history` + `agent_contributions` + `node_runs`; con él, además, un span por nodo exportado.

## Lo que entra y lo que no entra

**Entra:**

- `app/generation/agentic/estimation_supervisor/` con `state.py`, `schemas.py`, `privilege.py`,
  `agents.py`, `supervisor.py`, `gate.py`, `build.py` y `render.py`.
- `SupervisorState(EstimationState)` con `routing_history` y `agent_contributions` como acumuladores
  keyed idempotentes ante re-ejecución.
- La tabla declarativa `AGENT_PRIVILEGES` + `assert_allowed` / `guarded_dispatch` sobre el
  `dispatch_tool` de S12, con `PrivilegeViolation` y registro de denegación.
- Los cuatro agentes como funciones puras `state → partial update`, cada uno con exactamente sus
  tools: `requirements_extractor` (ninguna), `budget_searcher` (`search_budgets`),
  `estimate_generator` (`calculate_estimate`), `coherence_validator` (`validate_estimate`).
- El supervisor a mano: `Command[Literal[...]]`, decisión estructurada, digest factual del estado,
  presupuesto de pasos, guardia de legalidad, fallback determinista. Nada de `create_supervisor`.
- La puerta humana por señal: `review_reasons` pura, tres disparadores configurables,
  `interrupt()` **antes** de cualquier escritura, decisión humana plegada en el estado.
- `build_supervisor_graph(...)` con la estrella: edges estáticos de retorno, salidas dinámicas por
  `Command`, `destinations=` declarados explícitos, una única salida por `human_review_gate → END`.
- Compilación en el lifespan (`app.state.supervisor_graph`, mismo `open_checkpointer()` que S13) y
  `get_supervisor_graph_dependencies()` (o equivalente) en `app/dependencies.py`.
- `app/api/supervisor_estimation.py` con los tres endpoints (`POST .../from-transcript`,
  `POST .../estimations/{id}/resume`, `GET .../estimations/{id}/state`), thread
  `s14:{estimation_id}`, 503 sin grafo, 502 en fallo de ejecución, 409 al reanudar sin pausa
  pendiente, `run_text` renderizado en servidor.
- Script CLI `scripts/run_supervisor_s14.py` con `--transcript`, `--estimation-id`, `--memory`,
  `--stub`, `--resume`, `--decision`, `--violate` y `--out`.
- UI en `business-backend/`: `src/supervisorEstimationClient.js`, `src/routes/supervisorEstimations.js`,
  `views/supervisor-estimations/` con `new.ejs`, `show.ejs`, `_routing_trace.ejs`,
  `_audit_trail.ejs`, `_awaiting_review.ejs` (aprobar / ajustar / rechazar) y `_estimate.ejs`, enlace
  en el header y descarga del `run_text` en `.txt`.
- Tests planos: `tests/test_supervisor_state.py`, `tests/test_supervisor_privilege.py`,
  `tests/test_supervisor_routing.py`, `tests/test_supervisor_agents.py`,
  `tests/test_supervisor_gate.py`, `tests/test_supervisor_graph.py`,
  `tests/test_supervisor_endpoint.py` (+ `test/supervisorEstimations.test.js` en `business-backend`).
- `examples/session-14/` con `sample_transcript_edge_case.txt`, `sample_transcript_happy_path.txt` y
  la traza de entrega `trace_edge_case.txt`.
- `docs/sesion-14-sistema-multi-agente.md` con la ejecución real (pausa + reanudación) y la
  evidencia de persistencia.
- Nivel 3 (opcional, especificado): auditoría estructurada completa — cada acción de agente como
  evento `agent_action` (agente, tool, input digerido, resultado, duración) de forma que una
  ejecución entera sea reconstruible desde el log.

**No entra:**

- **Competición entre agentes**: nada de estimador conservador vs agresivo con sintetizador. Esa es
  la segunda topología del artículo — gastar al doble o al triple para atacar incertidumbre — y es
  el caso estrella del directo. Si la traes ahora, el directo no tiene carne.
- **Tools nuevas**: no se crea ninguna. Se reparten las tres de S12 (más `derive_task_hours`, que
  queda fuera de este flujo: el generador usa `calculate_estimate`). Ni `create_supervisor` ni
  frameworks de multi-agente: el enrutado a mano es el ejercicio.
- Cambios en el grafo live de S13, en el bucle de S12, en el pipeline RAG, en el wizard, en los
  corpus o en los endpoints existentes. `/graph/*` sigue sirviendo el grafo live; `/supervisor/*` es
  un camino adicional.
- Migraciones de Alembic e infraestructura nueva: el checkpointer es el de S13, compartido, con
  namespace de thread.
- Reintentos con backoff, timeouts por nodo, circuit breakers: si un agente falla, es fallo blando a
  `errors` (o 502 en el endpoint), nada más.
- Paralelización del `budget_searcher`: sigue secuencial por componente. Medir el coste de lo
  secuencial y paralelizar sigue siendo terreno del directo.

## Datos para el ejercicio

### Transcripciones

`examples/session-14/` (nuevas). La **happy path** describe un CRUD conocido con buen precedente
histórico: la puerta no se dispara y la ejecución cruza de principio a fin sin parar — la prueba de
que la pausa es condicional. El **edge case** es el del enunciado: al menos un módulo de integración
sin precedente en el corpus (y lenguaje que empuja la confianza hacia abajo), diseñado para que
`review_reasons` devuelva al menos un motivo. La primera depura la mecánica barato; la segunda es el
input de los criterios de aceptación y de la traza de entrega.

### El estado del supervisor

`state.py` — el `EstimationState` de S13 heredado, con las dos adiciones keyed:

```python
from __future__ import annotations

from typing import Annotated, Any, Callable, Optional

from typing_extensions import TypedDict

from app.generation.agentic.estimation_graph.state import EstimationState


class AgentContribution(TypedDict, total=False):
    """One auditable action: which agent, which tool, what happened.

    ``outcome`` is "ok" | "denied" | "error". ``tool`` is None for model-only
    work (the requirements extractor) so the trail has no holes. ``args_digest``
    is a short SHA-256 of the canonical arguments: it proves identity without
    dumping a transcript into the log — and it is part of the reducer key
    because one agent legitimately calls its tool once per component.
    """

    step: int
    agent: str
    action: str
    tool: Optional[str]
    outcome: str
    summary: str
    args_digest: Optional[str]
    duration_ms: Optional[int]


class RoutingRecord(TypedDict, total=False):
    """One supervisor decision.

    ``source`` records WHO actually decided: "llm" when the model's choice
    stood, "fallback" when the legality guard or the step budget overrode it.
    Without it a trace cannot tell a model that routed well from one that was
    corrected on every step.
    """

    step: int
    next_agent: str
    reason: str
    source: str


def _keyed_append(
    existing: list[dict] | None,
    new: list[dict] | None,
    *,
    key: Callable[[dict], tuple],
) -> list[dict]:
    """Append-only accumulator that is IDEMPOTENT under node re-execution.

    Rows keep first-seen insertion order (an audit trail must read
    chronologically); a repeated key merges into the existing row in place
    instead of appending a second one. That is what makes the trail survive a
    human resume without growing phantom rows — same argument as
    ``merge_task_hours`` in Session 13's live graph.
    """
    merged: dict[tuple, dict] = {}
    for item in list(existing or []) + list(new or []):
        item_key = key(item)
        merged[item_key] = {**merged.get(item_key, {}), **item}
    return list(merged.values())


def _contribution_key(contribution: dict) -> tuple:
    return (
        contribution.get("step"),
        contribution.get("agent"),
        contribution.get("action"),
        contribution.get("args_digest"),
    )


def _routing_key(record: dict) -> tuple:
    return (record.get("step"),)


class SupervisorState(EstimationState, total=False):
    """Session 14's shared state: Session 13's, EXTENDED.

    TypedDict inheritance folds the parent's reducers into this channel set,
    so ``budget_matches`` and ``errors`` arrive already correct. The Session 13
    live channels come along empty — cheaper than duplicating them, invisible
    over HTTP.
    """

    supervisor_steps: int

    # Facts written by coherence_validator; the verdict lives in gate.py.
    confidence: Optional[float]
    out_of_range: bool
    grounded_components: int

    routing_history: Annotated[list[RoutingRecord], _keyed_append_reducer]
    agent_contributions: Annotated[list[AgentContribution], _keyed_append_reducer]

    human_decision: Optional[dict]  # the reviewer's payload, folded in on resume
```

(`_keyed_append_reducer` son las parciales de `_keyed_append` con cada clave — el listado es la
forma, no el literal.) La prueba de que los reducers funcionan viene en los tests del Paso 9: dos
actualizaciones con la misma clave dejan **una** fila fusionada, no dos.

## Ejercicio paso a paso

### Paso 0 — Settings

Añade a `app/config.py`:

```python
supervisor_routing_model: str = "gpt-5-mini"
supervisor_max_steps: int = 12
supervisor_confidence_threshold: float = 0.6
supervisor_min_grounded_ratio: float = 0.5
supervisor_audit_args_preview_chars: int = 200
```

`supervisor_max_steps = 12` es el techo duro: cuatro especialistas + la puerta son cinco saltos en el
caso feliz; el margen cubre un reenvío razonable (p. ej. volver a `budget_searcher` tras un problema
blando) sin dejar sitio a un ping-pong infinito.

### Paso 1 — Estado

`estimation_supervisor/state.py` como el listado de arriba. Fíjate en el reparto que ya está en el
propio shape: `coherence_validator` escribe **hechos** (`confidence`, `out_of_range`,
`grounded_components`); `gate.py` posee el **veredicto**. Ese reparto es el que permite mover el
umbral por configuración sin tocar el validador.

### Paso 2 — Schemas

`estimation_supervisor/schemas.py`, modelos Pydantic con descripciones en inglés:

1. **La decisión de enrutado.** `SupervisorDecision` con `next_agent:
   Literal["requirements_extractor", "budget_searcher", "estimate_generator",
   "coherence_validator", "finish"]` y `reason: str`. Es lo que `complete_structured` valida con
   Instructor para la llamada del supervisor: el `Literal` hace que el modelo no pueda inventarse un
   quinto especialista.

2. **La señal del validador.** `ConfidenceAssessment` — lo que `coherence_validator` extrae de la
   salida de `validate_estimate` más la cobertura de componentes: `confidence: float`,
   `out_of_range: bool`, `grounded_components: int`. Es un cálculo pequeño y determinista sobre el
   estado (proporción de componentes presupuestados, issues del guardrail, dispersión de las
   referencias); documentarlo como schema obliga a fijar sus límites.

3. **Contrato HTTP.** `SupervisorEstimateRequest` (`transcript: str`, `estimation_id: str | None`),
   `SupervisorResumeRequest` (`decision: Literal["approve", "adjust", "reject"]`,
   `estimate_overrides: dict | None`, `note: str | None`), `PendingHumanReview` (`gate`, `reasons`,
   `confidence`, `threshold`, `estimate`, `validation`) y `SupervisorRunState` (`estimation_id`,
   `state: "running" | "paused" | "completed"`, `status`, `pending_review`, `estimate`,
   `confidence`, `requirements`, `components`, `budget_matches`, `routing_history`,
   `agent_contributions`, `human_decision`, `errors`, `run_text`). Mismo estilo de validación y
   errores que el request del grafo S13 (422 por FastAPI).

### Paso 3 — Privilegio

`estimation_supervisor/privilege.py`. "Cada agente solo accede a sus tools" es una frase hasta que
algo lo aplica. Este módulo es la aplicación:

```python
AGENT_PRIVILEGES: dict[str, frozenset[str]] = {
    # Routes only: holding no tools is what keeps the supervisor a router
    # rather than a fifth worker that happens to also dispatch.
    "supervisor": frozenset(),
    # NO business tools: pure reasoning over the transcript. The emptiness
    # of this row is the point, not an oversight.
    "requirements_extractor": frozenset(),
    "budget_searcher": frozenset({"search_budgets"}),
    "estimate_generator": frozenset({"calculate_estimate"}),
    "coherence_validator": frozenset({"validate_estimate"}),
}
```

- `allowed_tools(agent) -> frozenset[str]`: agente desconocido → ningún privilegio.
- `assert_allowed(agent, tool)`: lanza `PrivilegeViolation` (nuestra excepción, con agente, tool y
  allowlist en el mensaje) si la tool no está en la tabla.
- `guarded_dispatch(agent, tool, raw_args, *, backend)`: comprueba la tabla **antes** de ejecutar,
  envuelve el `dispatch_tool` de S12 (no lo reemplaza) y registra cada intento — permitido o
  denegado — con structlog. Una denegación **no rompe el run**: devuelve un outcome `"denied"` que
  el agente trata como observación de error. El porqué es doble: un agente que intenta algo fuera
  de su privilegio es un bug de prompt, no un motivo para perder la ejecución entera; y una
  denegación silenciosa no es auditable.
- `_digest(args)`: SHA-256 corto y estable de los argumentos canonizados — prueba identidad sin
  volcar una transcripción al log.
- Nivel 3: `record_model_action(...)` para auditar también las acciones **sin tool** (las dos
  llamadas del extractor, la decisión del supervisor). Sin esto, el agente sin tools sería invisible
  en la traza y "la ejecución se reconstruye desde el log" dejaría de ser verdad silenciosamente.

El test de este paso (`test_supervisor_privilege.py`) espía el `dispatch_tool` real y demuestra que
una llamada denegada **nunca lo alcanza**.

### Paso 4 — Agentes

`estimation_supervisor/agents.py`. Cada agente es una **fábrica de clausura** que recibe sus
dependencias inyectadas y devuelve la función nodo. Todos comparten la misma forma: reciben el
estado, devuelven una actualización parcial. Todos pasan por el helper de trazado de S13 (un span
`agent: <name>` + una fila en `node_runs`).

Los cuatro agentes:

1. **`make_requirements_extractor(llm_wrapper)`** — transcripción → requisitos → componentes. **Dos**
   llamadas a `complete_structured` (con `_EXTRACT_SYSTEM_PROMPT` y `_CLASSIFY_SYSTEM_PROMPT`
   importados de `nodes.py`, `model_override=settings.graph_extraction_model`), **cero** tools. El
   mínimo privilegio aquí es estructural, no prometido: la función nunca pasa por el camino de tools
   de `guarded_dispatch`, y su fila en `AGENT_PRIVILEGES` es el conjunto vacío. Devuelve
   `{"requirements": [...], "components": [...]}` y sus contribuciones de auditoría.

2. **`make_budget_searcher(backend)`** — por cada componente, una llamada a `guarded_dispatch(
   "budget_searcher", "search_budgets", {"query": "<name> (<category>)", ...}, backend=backend)`.
   De cada ítem recuperado toma `estimated_hours`, `budget_id` y `distance` y añade el `BudgetMatch`.
   Un fallo de recuperación de un componente es *soft*: `errors.append(...)` y se sigue. Devuelve
   solo los matches **nuevos**: el reducer del padre los concatena. Fíjate en que el agente no
   ejecuta retrieval: delega en la tool, y la tool en el `BudgetSearchBackend` inyectado.

3. **`make_estimate_generator()`** — consolida `components` + `budget_matches` en la estimación
   llamando a `guarded_dispatch("estimate_generator", "calculate_estimate", ...)` con las
   referencias emparejadas por nombre (con la normalización de S13: minúsculas, strip de sufijos).
   Determinista, sin LLM. La tool es la de S12 tal cual: mediana × contingencia, `unbudgeted` a 0 h.

4. **`make_coherence_validator()`** — ejecuta `guarded_dispatch("coherence_validator",
   "validate_estimate", ...)` con los guardrails de S12 y además **escribe los hechos de la señal**:
   `confidence` (calculada de la cobertura y los issues: la forma exacta es tuya, pero tiene que ser
   una función pura del estado, determinista y documentada), `out_of_range` y `grounded_components`.
   No decide si hay pausa — eso es de la puerta.

Cada agente devuelve también sus filas de `agent_contributions`, de modo que la traza de auditoría
se ensambla por reducer y los agentes siguen siendo puros. Los logs con structlog y el `request_id`
de `stage_logging` (`supervisor.agent.budget_searcher`, ...) en inglés, igual que el resto del
servicio.

### Paso 5 — El supervisor

`estimation_supervisor/supervisor.py`. El nodo que decide **quién** actúa. La frontera de la sesión:
en S13 el orden estaba escrito en `build.py`; aquí el modelo lee el estado y elige, y el grafo
obedece. Construido a mano con `StateGraph` + `Command` porque cada decisión de enrutado tiene que
ser visible, sobreescribible y trazable — y eso significa que la decisión es **nuestro** código:

```python
def make_supervisor(
    llm_wrapper: LLMWrapper,
    *,
    max_steps: int,
) -> NodeFn:
    """Route by reading the state; three deterministic brakes decide if the
    model's choice survives: a step budget, a legality guard, a fallback."""

    async def supervisor(
        state: SupervisorState,
    ) -> Command[
        Literal[
            "requirements_extractor",
            "budget_searcher",
            "estimate_generator",
            "coherence_validator",
            "human_review_gate",
            "__end__",
        ]
    ]:
        ...
        return Command(goto=next_agent, update={...})

    return supervisor
```

Las piezas:

1. **El digest factual.** `_summarise(state) -> str`: cuántos caracteres de transcripción, cuántos
   requisitos, cuántos componentes (y sus nombres), cuántos matches cubriendo cuántos componentes, si
   hay estimación, si hay validación, quién ya fue despachado. **No** la transcripción, **no** un
   historial de mensajes. Es la decisión explícita sobre la pérdida de contexto en las transiciones:
   pasar todo hace el contexto crecer sin control; pasar un resumen convierte el resumen en cuello de
   botella. Para **enrutar** solo hace falta saber qué existe, no qué dice.

2. **El system prompt del router.** El especialista, qué produce cada uno y qué necesita; las reglas
   ("elige el UNO que puede avanzar ahora", "nunca elijas a alguien cuyas entradas no existen",
   "nunca re-despaches a alguien que ya actuó", "elige finish cuando la estimación esté producida Y
   validada", "explica tu elección en una línea").

3. **El presupuesto de pasos.** `supervisor_steps` crece en cada pasada por el supervisor; a
   `max_steps`, el fallback fuerza el final. Topología cíclica + router LLM es exactamente cómo un
   grafo se queda a ping-pong para siempre; el contador es el techo duro de bucles **y** de gasto.

4. **La guardia de legalidad.** `_is_legal(target, state)`: rechaza un objetivo cuyas entradas aún
   no existen (buscar presupuestos antes de clasificar componentes) y re-visitas de un agente que
   **ya fue despachado** — cuidado con la trampa: la clave es el `routing_history`, no si el canal de
   salida está poblado. Una búsqueda que legítimamente no encuentra nada deja `budget_matches`
   vacío, y un check basado en salida lo leería como "aún no hecho" y enrutaría de vuelta para
   siempre. "¿Actuó?" es la pregunta honesta; "¿produjo?" es otra pregunta, y la responde el
   validador.

5. **El fallback determinista.** La escalera de dependencias canónica
   (`requirements_extractor → budget_searcher → estimate_generator → coherence_validator → gate`),
   usada cuando el modelo lanza, devuelve un objetivo ilegal o está caído. El grafo termina
   correctamente con el LLM del router completamente roto — lo que además mantiene los tests sin
   red.

6. **La fila de enrutado.** Cada decisión deja una `RoutingRecord` (paso, objetivo, razón del modelo
   o del freno, y `source: "llm" | "fallback" | "limit"`). Enrutado que no está en el estado es
   enrutado que nadie puede auditar. Sin `source`, una traza no distingue un modelo que enrutó bien
   de uno que fue corregido en cada paso.

Sin knob de temperatura: `complete_structured` no lo expone y añadirlo tocaría `foundation`, del que
todo depende. El presupuesto de determinismo se gasta en el `Literal` del schema, la guardia de
legalidad y el digest compacto.

### Paso 6 — La puerta humana

`estimation_supervisor/gate.py`. Los gates de S13 pausan **incondicionalmente** en puntos fijos.
Este pausa por **señal**: el grafo corre sin supervisión cuando los números están bien fundados y se
para para una persona exactamente cuando no lo están — un gate que siempre dispara es un
formulario, no un control.

```python
def review_reasons(state: SupervisorState) -> list[str]:
    """The trigger conditions that currently hold. Empty list == ship it.

    A PURE function of state: no I/O, no clock, no random draw. That is not
    tidiness, it is a correctness requirement — interrupt() re-executes this
    node on resume, so the pause/no-pause branch MUST be taken the same way
    the second time.
    """
    reasons: list[str] = []
    confidence = state.get("confidence")
    if confidence is not None and confidence < settings.supervisor_confidence_threshold:
        reasons.append(
            f"confidence {confidence:.2f} is below the "
            f"{settings.supervisor_confidence_threshold:.2f} threshold"
        )
    if state.get("out_of_range"):
        reasons.append(
            "at least one component falls outside the plausible range "
            "implied by its historical references"
        )
    total = len(state.get("components") or [])
    grounded = state.get("grounded_components") or 0
    if total and (grounded / total) < settings.supervisor_min_grounded_ratio:
        reasons.append(
            f"only {grounded}/{total} components have any precedent in the historical budgets"
        )
    return reasons
```

- **`interrupt()` primero, siempre**: antes de cualquier escritura de estado y fuera del span. Al
  reanudar, LangGraph **re-ejecuta el nodo desde arriba**: lo que se escriba antes del interrupt se
  escribe dos veces. El reducer keyed lo repararía — y eso sería peor que el bug, porque lo
  escondería. La disciplina es el mecanismo; el reducer, la red de seguridad.
- **El payload del interrupt** es lo que la persona necesita para decidir: `{"reasons": [...],
  "confidence": ..., "threshold": ..., "estimate": ..., "validation": ...}`.
- **El plegado de la decisión.** `approve` → `status = "validated"`; `adjust` → los
  `estimate_overrides` se fusionan sobre la estimación **y el total se re-deriva de los componentes**
  (la fusión es superficial: sin re-derivar, un revisor que edita componentes dejaría un total que
  le contradice); `reject` → `status = "rejected"` y la estimación se conserva **verbatim**: una
  estimación rechazada es evidencia, y sobreescribirla destruiría lo que el revisor estaba mirando.
- La puerta devuelve un dict plano, no un `Command`: mezclar `interrupt()` con un retorno `Command`
  es legal, pero el camino de resume re-ejecuta y tendría que reconstruir el mismo `Command` — una
  cosa más que salir mal, sin beneficio cuando solo hay un destino.

### Paso 7 — Cableado y lifespan

`estimation_supervisor/build.py`. La topología es una **estrella**:

```text
            START
              │
              ▼
       ┌─▶ supervisor ──Command(goto)──┬──▶ requirements_extractor ──┐
       │                               ├──▶ budget_searcher ─────────┤
       │                               ├──▶ estimate_generator ──────┤
       └──────── static return ────────┼──▶ coherence_validator ─────┘
         edges                         │
                                       └──▶ human_review_gate ──▶ END
```

```python
def build_supervisor_graph(
    *,
    llm_wrapper: LLMWrapper,
    backend: BudgetSearchBackend,
    checkpointer=None,
):
    builder = StateGraph(SupervisorState)
    builder.add_node(
        "supervisor",
        make_supervisor(llm_wrapper, max_steps=settings.supervisor_max_steps),
        # Declared EXPLICITLY, not inferred: with `from __future__ import
        # annotations` the Command return hint is a string at runtime and
        # LangGraph's destination inference cannot be relied on.
        destinations=(
            "requirements_extractor",
            "budget_searcher",
            "estimate_generator",
            "coherence_validator",
            "human_review_gate",
        ),
    )
    for name, fn in AGENT_NODES.items():
        builder.add_node(name, fn)
    builder.add_node("human_review_gate", human_review_gate)

    builder.add_edge(START, "supervisor")
    for name in AGENT_NODES:
        # Every specialist hands control BACK to the router. These return
        # edges make the graph cyclic — and make the step budget mandatory.
        builder.add_edge(name, "supervisor")
    builder.add_edge("human_review_gate", END)

    return builder.compile(checkpointer=checkpointer)
```

- **Edges dinámicos**: los cinco handovers `supervisor → {agentes, puerta}` no existen en la
  definición del grafo — los dibuja `Command(goto=...)` en runtime. Ese es el punto de la sesión.
- **Edges estáticos**: `START → supervisor`, los cuatro retornos `agente → supervisor` y
  `human_review_gate → END`. Seis en total.
- **Una única salida**: se llegue a `END` tras una pausa humana o de corrido, es por la misma arista.
  Una salida es mucho más fácil de razonar que dos.
- El checkpointer es **obligatorio para la puerta** (un `None` compila pero no puede pausar y
  volver); en la app es el `AsyncPostgresSaver` compartido de S13, en tests un `MemorySaver`.

En `app/main.py` (lifespan): dentro del mismo `async with open_checkpointer() as cp:` de S13,
construye **también** el grafo del supervisor (`get_llm_wrapper()` +
`make_budget_search_backend(...)` con los settings del grafo) y guárdalo en
`app.state.supervisor_graph`. Si no se puede construir, queda a `None` y los endpoints responden
503. Un solo checkpointer, dos grafos, cero infraestructura nueva.

### Paso 8 — Endpoints

`app/api/supervisor_estimation.py`, registrado en `app/main.py` con `prefix="/api/v1"`. Tres verbos
sobre un `thread_id`, misma postura que el router del grafo S13:

- **`POST /supervisor/estimate/from-transcript`** — arranca. `estimation_id = payload.estimation_id
  or str(uuid4())`; `config = {"configurable": {"thread_id": f"s14:{estimation_id}"}}` (el prefijo
  evita que un `estimation_id` enviado a `/graph` y a `/supervisor` intercale dos estados
  incompatibles en un hilo). `ainvoke` dentro de un `log_stage("supervisor_estimate", ...)` para
  correlacionar con el `request_id`; cualquier excepción → 502 genérico. Después, `aget_state` y
  `_snapshot_to_run_state`: si hay `next` poblado **e** interrupts presentes, `state = "paused"` y
  `status = "awaiting_human_review"` con `pending_review` a partir del payload del interrupt.
  **Derivado, nunca almacenado**: mientras está pausada, la ejecución está genuinamente a medias
  dentro del nodo de la puerta.
- **`POST /supervisor/estimations/{estimation_id}/resume`** — reanuda. `Command(resume=payload)`
  sobre el mismo `thread_id`; sin pausa pendiente → 409. La decisión (`approve` / `adjust` /
  `reject` + `estimate_overrides`) se pliega en el estado por la puerta y el grafo corre hasta el
  final.
- **`GET /supervisor/estimations/{estimation_id}/state`** — lee el snapshot, para que una UI
  recupere una pausa antigua (o un revisor vuelva a un caso abierto ayer).

La respuesta `SupervisorRunState` lleva, además de lo de siempre (`estimate`, `requirements`,
`components`, `budget_matches`, `errors`), las dos trazas nuevas — `routing_history` y
`agent_contributions` — y el `run_text` renderizado en servidor (patrón S12/S13: la UI pinta y
descarga sin duplicar formato en JavaScript). Rate limit 10/min, `graph = getattr(request.app.state,
"supervisor_graph", None)`; `None` → 503.

El resto del sistema no se entera: `boss`, `critic`, el agente S12, el grafo live S13 y el pipeline
RAG siguen igual.

### Paso 9 — Script CLI

`scripts/run_supervisor_s14.py`, siguiendo la convención de `run_graph_s13.py`, e imprimiendo las
cuatro cosas que el ejercicio pide poder ver: **enrutado** (cada decisión, su razón y si la elección
del modelo sobrevivió), **privilegio** (la tabla declarada), **auditoría** (cada acción, incluidas
las denegadas) y **revisión humana** (si la puerta disparó, por qué, y con qué decisión se
reanudó):

- `--transcript PATH` (default `examples/session-14/sample_transcript_edge_case.txt`).
- `--estimation-id ID` (default derivado del nombre del fichero; es el `thread_id`, con prefijo).
- `--memory`: `MemorySaver` en proceso en lugar del checkpointer de Postgres.
- `--stub`: reutiliza `examples/session-12/offline_budget_stub.py` como backend de recuperación.
- `--resume ID --decision approve|adjust|reject [--override json]`: reanuda una pausa existente.
- `--violate`: sonda del Nivel 3 — hace que un agente intente una tool fuera de su privilegio
  (inyectando una llamada ilegal en el `budget_searcher`) y enseña la denegación aterrizando en la
  auditoría **sin matar el run**.
- `--out PATH`: escribe la ejecución renderizada (default `examples/session-14/trace_edge_case.txt`).

**Disciplina de coste** (documentada en el docstring del script): primero la mecánica con `--memory
--stub` sobre la transcripción **happy path** — la puerta no dispara y gastas lo mínimo en ver el
enrutado completo; la ejecución de entrega es el camino real (checkpointer de Postgres + retrieval
real) sobre el **edge case**, pausando y reanudando con `--resume`, y su traza se guarda con
`--out` y se copia al documento de resultados.

### Paso 10 — UI

En `business-backend/`, replicando el patrón de `graph-estimations` de S13 y ampliándolo con la bandeja
de revisión:

- `src/supervisorEstimationClient.js` — `HttpSupervisorEstimationClient` con el estilo de
  `graphEstimationClient.js`: `fetch` nativo con timeout, cabecera `X-API-Key` si aplica, clase de
  error propia, `#post` que parsea el `detail` de FastAPI. Tres métodos:
  `estimateFromTranscript(transcript, estimationId?)`,
  `resumeEstimation(estimationId, decision, overrides?)` y `getRunState(estimationId)`.
- `src/routes/supervisorEstimations.js` — `supervisorEstimationsRouter({ supervisorClient })`:
  `GET /supervisor-estimations/new`, `POST /supervisor-estimations` (ejecuta; si la respuesta viene
  `awaiting_human_review`, renderiza el show con la bandeja) y `POST
  /supervisor-estimations/:id/resume` (reanuda con la decisión del formulario y re-renderiza).
- `views/supervisor-estimations/` — `new.ejs` (textarea de transcripción, mismo patrón `.field` /
  `.btn-primary`), `show.ejs` (cabecera con `estimation_id` y badge de `status`), los parciales
  `_routing_trace.ejs` (una fila por `RoutingRecord`: paso, objetivo, razón, badge de `source`),
  `_audit_trail.ejs` (una fila por `AgentContribution`: agente, tool, outcome, duración),
  `_awaiting_review.ejs` (los `reasons` del pending review + el estimate + el formulario
  aprobar/ajustar/rechazar; el formulario de ajuste expone los overrides como JSON validado) y
  `_estimate.ejs` (componentes con horas, referencias y rationale; total).
- Botón **Descargar ejecución (.txt)** que baja el `run_text` tal cual (blob client-side).
- Enlace en `views/partials/header.ejs` y montaje condicional en `src/app.js`, con el cliente
  construido en `src/server.js` desde `config.estimatorApiBaseUrl`. Si tocas clases nuevas, relanza
  `npm run build:css`.

### Paso 11 — Tests

Planos, con dobles, sin red ni Postgres:

- `tests/test_supervisor_state.py` — la herencia trae los reducers del padre (`budget_matches`
  concatena) y los nuevos son keyed: dos actualizaciones con la misma clave dejan una fila
  fusionada; claves distintas (p. ej. distinto `args_digest`) dejan dos. Un dict parcial no exige
  todas las claves.
- `tests/test_supervisor_privilege.py` — la tabla: el extractor y el supervisor no tienen tools; un
  agente desconocido tampoco. `guarded_dispatch` deniega fuera de tabla **sin alcanzar** al
  `dispatch_tool` real (espía sobre el seam), registra la denegación y devuelve outcome `"denied"`
  sin lanzar. Dentro de tabla, ejecuta y registra.
- `tests/test_supervisor_routing.py` — con un `LLMWrapper` falso: la decisión del modelo pasa cuando
  es legal; un objetivo ilegal (buscar antes de clasificar, re-despachar a quien ya actuó) cae al
  fallback; el modelo roto cae al fallback; el paso `max_steps` fuerza el final. `_summarise`
  contiene los hechos y no la transcripción.
- `tests/test_supervisor_agents.py` — con dobles: el extractor devuelve exactamente lo que el modelo
  estructurado dice, sin claves extra ni tools; el buscador delega en `guarded_dispatch` una vez por
  componente y un fallo blando acaba en `errors`; el generador es determinista (mediana +
  contingencia, `unbudgeted` a 0 h, emparejado por nombre tolerante a drift); el validador escribe
  hechos (`confidence`, `out_of_range`, `grounded_components`) y no decide la pausa.
- `tests/test_supervisor_gate.py` — `review_reasons` dispara por cada condición por separado y por
  ninguna con la happy path; es pura (misma entrada, misma salida). La puerta: sin motivos cae al
  END; con motivos, el `interrupt` se dispara con el payload correcto; `approve`/`adjust`/`reject`
  pliegan la decisión como el Paso 6 describe (incluido el total re-derivado tras un ajuste y el
  estimate conservado tras un rechazo).
- `tests/test_supervisor_graph.py` — el grafo entero con `MemorySaver` y dobles: corre de START a
  END en la happy path; el edge case pausa (`snapshot.next` poblado) y `Command(resume=...)`
  termina el run con `human_decision` en el estado; dos `thread_id` distintos no comparten estado;
  con el router roto (doble que lanza), el fallback lleva el grafo al final de todos modos.
- `tests/test_supervisor_endpoint.py` — con dependency overrides / app de prueba:
  `app.state.supervisor_graph` a `None` → 503; grafo falso → 200 con `status`, `routing_history`,
  `run_text`; pausa → `status = "awaiting_human_review"` con `pending_review`; resume sin pausa →
  409; resume con pausa → 200 y terminado.
- `business-backend/test/supervisorEstimations.test.js` — node:test + supertest contra `createApp` con un
  `fakeClient()`: GET del formulario, transcripción corta → re-render con error, ejecución con
  pausa → show con la bandeja y el formulario de decisión, resume → show completado, botón de
  descarga.

Y `tests/test_layering.py` debe seguir en verde **sin tocarlo**: esa es la prueba de que la inyección
está bien hecha (ni el supervisor ni los agentes importan `app.dependencies`; el paquete no importa
`app.generation.rag`).

### Paso 12 — Documento de resultados

`docs/sesion-14-sistema-multi-agente.md`, con:

1. Qué se construyó (paquete, estrella, privilegio, puerta, endpoints, UI) y qué se reutilizó de
   S12–S13.
2. La **traza real** de la ejecución de entrega sobre `sample_transcript_edge_case.txt` (la misma
   que `examples/session-14/trace_edge_case.txt`): el `routing_history` completo con la razón de
   cada salto y su `source`, las contribuciones de auditoría, el disparo de la puerta con sus
   `reasons`, la decisión humana y el estado final.
3. La **traza happy path** (sin pausa) como contraste: la puerta es condicional y las dos
   ejecuciones lo demuestran.
4. Evidencia de persistencia: el `thread_id` usado (`s14:...`) y una consulta a las tablas del
   checkpointer mostrando el estado pausado ANTES del resume y terminado DESPUÉS.
5. Una nota de 2–3 frases sobre el coste del enrutado: cuántas llamadas al modelo hizo el supervisor
   que no produjeron trabajo (solo decidieron) frente a las dos del extractor — el precio exacto de
   cruzar la frontera, en tu propia factura.

## Entregables

- `app/generation/agentic/estimation_supervisor/` (`state.py`, `schemas.py`, `privilege.py`,
  `agents.py`, `supervisor.py`, `gate.py`, `build.py`, `render.py`).
- Settings del supervisor en `app/config.py`; wiring y compilación en el lifespan de
  `app/main.py` (`app.state.supervisor_graph`, compartiendo el checkpointer de S13).
- `app/api/supervisor_estimation.py` con los tres endpoints y su registro.
- `scripts/run_supervisor_s14.py`.
- `examples/session-14/` con las dos transcripciones y `trace_edge_case.txt` con la traza de la
  ejecución de entrega (pausa + reanudación).
- UI en `business-backend/` (cliente, rutas, vistas con bandeja de revisión, header, descarga) y su test.
- `tests/test_supervisor_*.py` (state, privilege, routing, agents, gate, graph, endpoint).
- `docs/sesion-14-sistema-multi-agente.md` con la evidencia real.

## Criterios de aceptación

Con `sample_transcript_edge_case.txt`, camino real (Postgres + retrieval), en orden:

- [ ] El supervisor está construido a mano con `StateGraph` + `Command`; **cada decisión de
      enrutado** aparece en la traza (`routing_history` con objetivo, razón y `source`).
- [ ] Cada agente accede solo a sus tools (mínimo privilegio): la tabla `AGENT_PRIVILEGES` existe,
      `guarded_dispatch` la aplica antes de ejecutar, y el extractor no usa ninguna tool de negocio.
- [ ] El estado es tipado, **heredado** del de la S13, con los acumuladores keyed
      (`routing_history`, `agent_contributions`) funcionando e idempotentes ante reanudación (los
      tests lo demuestran).
- [ ] El grafo corre de principio a fin en la happy path y el endpoint devuelve la estimación con
      su `status`; el contrato hacia el backend de negocio es el de siempre (transcripción →
      estimación estructurada), con la única adición documentada del `awaiting_human_review`.
- [ ] La pausa humana se dispara con la señal de confianza sobre el edge case y persiste en el
      checkpoint; el endpoint devuelve `status = "awaiting_human_review"` con los `reasons`.
- [ ] El endpoint de reanudación continúa el grafo desde el checkpoint con la decisión humana en el
      estado (aprobar / ajustar / rechazar), y el 409 cuando no hay nada pendiente.
- [ ] Existe una **traza completa** de una ejecución que pasa por la pausa y se reanuda, guardada en
      `examples/session-14/trace_edge_case.txt` y reproducida en el doc.
- [ ] `uv run pytest`, `ruff` y `mypy` en verde, incluido `tests/test_layering.py` sin cambios; y
      `npm test` en `business-backend` en verde.

## Checklist de verificación

- [ ] `estimation_supervisor/` no importa `app.dependencies` ni `app.generation.rag` (lo comprueba
      `test_layering.py`); el wiring vive en el composition root y el lifespan.
- [ ] Ninguna tool nueva: `guarded_dispatch` envuelve el `dispatch_tool` de S12; `calculate_estimate`
      se usa tal cual, en engineer-hours, sin conversión ÷8.
- [ ] El thread lleva prefijo `s14:` — el checkpointer es compartido con S13 y sin namespace un
      mismo `estimation_id` intercalaría dos topologías en un hilo.
- [ ] El supervisor tiene los tres frenos (paso máximo, legalidad, fallback) y cada decisión deja
      `RoutingRecord`; con el LLM del router caído, el grafo **termina** por el fallback.
- [ ] La legalidad de re-despacho se decide sobre `routing_history` ("¿actuó?"), nunca sobre si el
      canal de salida está poblado ("¿produjo?").
- [ ] `interrupt()` va primero: antes de cualquier escritura de estado y fuera del span; nada se
      escribe por encima del interrupt.
- [ ] `review_reasons` es una función pura del estado; los tres disparadores son configurables y el
      umbral por defecto está en `app/config.py`.
- [ ] `awaiting_human_review` se deriva del snapshot (`next` + interrupts), nunca se almacena en el
      estado.
- [ ] Un `reject` conserva la estimación verbatim; un `adjust` re-deriva el total desde los
      componentes.
- [ ] El grafo se compila una vez por arranque y vive en `app.state.supervisor_graph`; los endpoints
      responden 503 si no está. Un solo `open_checkpointer()` para S13 y S14.
- [ ] Los spans siguen el patrón `agent: <name>` / `supervisor: route` / `gate: human_review`; todo
      el código, docstrings, prompts, nombres de nodos y logs en inglés.
- [ ] La UI replica el patrón S13 (cliente, rutas, vistas con parciales, descarga) con la bandeja de
      revisión añadida, y `npm run build:css` está relanzado si se añadieron clases.
- [ ] `docs/sesion-14-sistema-multi-agente.md` contiene la traza real (pausa + resume) y la
      evidencia de persistencia, no ejemplos inventados.
- [ ] La rama es `feature/pre-session-14` y el PR apunta a `main`.

## Documentación de referencia

- Spec de la Sesión 13 (grafo LangGraph: estado, persistencia, observabilidad):
  [`sesion-13-grafo-langgraph-estimacion.md`](./sesion-13-grafo-langgraph-estimacion.md)
- Documento de resultados de la Sesión 13:
  [`../docs/sesion-13-grafo-langgraph.md`](../docs/sesion-13-grafo-langgraph.md)
- LangGraph — `Command`, enrutado dinámico y multi-agente:
  https://docs.langchain.com/oss/python/langgraph/graphs
- LangGraph — `interrupt()` y human-in-the-loop:
  https://docs.langchain.com/oss/python/langgraph/human_in_the_loop
- LangGraph — persistencia y checkpointers:
  https://docs.langchain.com/oss/python/langgraph/persistence
- Structlog — eventos estructurados:
  https://www.structlog.org/en/stable/

## Nota

**Qué es nuestro (y por qué).** El repo de referencia resuelve la sesión con un paquete anidado en
`domain/graph/supervisor/` cuyos agentes llaman a `get_llm_wrapper()` dentro del cuerpo del nodo,
trabaja en engineer-days (dividiendo entre 8) y aliasa `calculate_estimate` como `derive_task_hours`
porque su aritmética vive en otro sitio. Aquí nada de eso encaja: `test_layering.py` prohíbe esos
imports fuera del composition root (supervisor y agentes son clausuras con `LLMWrapper` y
`BudgetSearchBackend` inyectados, el grafo se compila en el lifespan), S12 fijó engineer-hours y
`calculate_estimate` ya existe y se usa tal cual (repartir tools no es crearlas), y el flujo vive en
un paquete hermano porque aquí conviven dos topologías sobre el mismo estado base. De la referencia
se toman las ideas — los tres frenos del supervisor, la disciplina interrupt-first, la tabla de
privilegios con dispatch guardado — y se reescriben sobre los contratos de este repo. El namespace
`s14:` del thread es nuestro y es load-bearing: el checkpointer se comparte con S13 y LangGraph no
va a quejarse de intercalar dos topologías en un hilo.

**Lo que NO hay que hacer.** No traig la competición (conservador vs agresivo + sintetizador): es la
segunda topología del artículo, se paga al doble o al triple, y es el caso estrella del directo — si
la traes ahora, el directo no tiene carne. No uses `create_supervisor` ni ningún framework de
multi-agente: el enrutado visible y a mano **es** el ejercicio. No crees tools nuevas ni reimplementes
el retrieval o el modelo de costes: se reparten las de S12. No conviertas horas a días. No compiles
el grafo por petición ni abras un segundo checkpointer: uno por arranque, compartido con S13 por
namespace. Y no escribas nada en el estado antes del `interrupt()` — el reducer keyed puede
repararlo, pero repararlo en silencio es esconder el bug, no arreglarlo.

**La trampa de la sesión.** Hay tres, y las tres son silenciosas. La primera: `interrupt()`
re-ejecuta el nodo desde arriba al reanudar. Cualquier escritura de estado (una fila de auditoría,
un span, un `status`) colocada antes del interrupt ocurre dos veces; los reducers keyed lo
absorben, y por eso mismo no lo verías en la traza — la disciplina interrupt-first no es
negociable y el test del gate existe para blindarla. La segunda: compartir checkpointer con S13 sin
namespace. El mismo `estimation_id` enviado a `/graph` y a `/supervisor` intercala dos estados
incompatibles en un hilo, y LangGraph intentará reanudar un
estado de S14 en la topología de S13 **sin quejarse** — el prefijo `s14:` y su test existen para
eso. Y la tercera: la
legalidad de re-despacho leída sobre la salida en vez de sobre el historial. Una búsqueda que no
encuentra nada deja `budget_matches` vacío; un check de "¿ya está hecho?" basado en el canal leería
eso como "falta" y enrutaría de vuelta al buscador para siempre — el bucle infinito que el presupuesto
de pasos existe para atajar, llegando por accidente y no por una mala decisión del modelo. "¿Actuó?"
es la pregunta honesta; "¿produjo?" la responde el validador.
