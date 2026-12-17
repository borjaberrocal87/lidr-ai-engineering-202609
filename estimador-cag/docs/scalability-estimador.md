# Escalabilidad y límites reales del estimador

Sesión 15 · Módulo 6

> **Nada de este documento está implementado.** Son límites reales de este
> sistema, medidos sobre este repositorio, con fichero y línea. Sirven para saber
> qué se rompería primero y en qué orden atacarlo — no para arreglarlo hoy.

---

## El número que importa

**El servicio IA atiende 5 operaciones de LLM simultáneas en una instancia de
1-2 vCPU.**

Y lo importante: **no está escrito en ninguna configuración**. Es la aritmética
del executor por defecto de `asyncio`, no un ajuste.

### 5 — el executor de asyncio

Todas las llamadas al LLM del servicio IA son síncronas envueltas en
`asyncio.to_thread`: **32 llamadas en 20 ficheros** (`generation/rag/estimator.py`,
`generation/rag/task_hours.py`, `generation/agentic/estimation_graph/nodes/*`,
embeddings, idempotencia…). `asyncio.to_thread` usa el executor **por defecto**
del bucle, que Python dimensiona a `min(32, cpu_count + 4)`.

**En una t3.medium (2 vCPU) eso son 5 o 6 hilos para todo el servicio.**

Una estimación fundamentada ocupa uno durante 30-120 s. A la sexta, las
peticiones **se encolan en silencio**: sin timeout, sin backpressure, sin 503.
El síntoma es que la latencia se dispara mientras la CPU está ociosa — justo el
patrón que más cuesta diagnosticar.

Peor: los abanicos no ayudan, compiten. `generation/rag/task_hours.py:279` hace
`asyncio.gather` sobre **todas** las tareas de **todos** los módulos sin límite:
una estructura de 40 tareas lanza 40 corrutinas peleando por 5 hilos.

### 1 — el worker de uvicorn

`ai-service/Dockerfile:54` arranca `uvicorn app.main:app` **sin `--workers`**:
un solo proceso, un solo bucle de eventos. Escalar horizontalmente hoy significa
más réplicas, no más workers — y eso choca con el estado del grafo LangGraph,
que vive en el checkpointer de Postgres (S13), no en memoria.

### La diferencia con el cuello de botella de Rails

El backend de negocio (Node/Express) **no** tiene el límite de "3 hilos Puma"
que documenta la lección de referencia: `fetch` sobre el event loop de Node es
**no bloqueante**, así que N peticiones de estimación en vuelo no retienen N
hilos de un pool pequeño. Su coste real es el **tiempo de espera**: cada
estimación cuelga una conexión abierta contra el servicio IA durante minutos
(`config.js`):

| Flujo | Timeout | Variable |
|---|---|---|
| Chunking Lab | 600 s | `CHUNKING_TIMEOUT_MS` |
| Agente (encadena llamadas) | 600 s | `AGENT_TIMEOUT_MS` |
| Grafo / generación | 300 s | `GRAPH_TIMEOUT_MS` / `RAG_GENERATE_TIMEOUT_MS` |
| RAG completo | 120 s | `RAG_TIMEOUT_MS` |

El cuello de botella del backend no es de CPU sino de **conexiones**: sin un
límite de concurrencia explícito, una ráfaga de Chunking Labs puede abrir
docenas de conexiones al servicio IA, que a su vez se encolan en sus 5 hilos.

---

## Lo que convierte "lento" en "caída"

El fallo más importante del sistema no es de rendimiento sino de diseño:

```
  N peticiones concurrentes (backend Node, sin límite)
        │
        ▼
  5 hilos de asyncio (servicio IA, 1 worker)
        │
        ▼
  cola sin backpressure → latencia explosiva, CPU ociosa
```

Ninguna capa frena la entrada: el rate limit de slowapi protege **por clave** y
**por minuto** (los techos: retrieval `120/minute`, los stages de estimación
`10-60/minute`, agente/grafo/supervisor `10-15/minute` — `app/api/*.py`), pero
un "por minuto" no impide que 10 peticiones caras lleguen **en el mismo segundo**
y se apilen en el executor.

---

## Qué se rompería primero (y el orden para atacarlo)

1. **Backpressure en el servicio IA.** Un semáforo sobre el número de llamadas
   LLM concurrentes (o un worker pool explícito) convertiría la cola silenciosa
   en un 503 honesto. Es el cambio de mayor retorno por línea.
2. **Límite de concurrencia en el backend Node.** Un tope de conexiones al
   servicio IA (o una cola propia) antes de reenviar.
3. **`asyncio.gather` con límite** en `task_hours.py:279` (p. ej. un
   `asyncio.Semaphore` por tanda) para que el fan-out no acaparen los 5 hilos.
4. **Réplicas del servicio IA** cuando el cuello deje de ser el executor y pase
   a ser Postgres/Redis — con el checkpointer de LangGraph ya externalizado, es
   viable, pero requiere resolver el arranque de migraciones con varias réplicas
   (`RUN_MIGRATIONS` en el override de producción).

---

## Fuentes (fichero y línea)

| Límite | Dónde |
|---|---|
| 1 worker de uvicorn | `ai-service/Dockerfile:54`, `docker-compose.yml:87` |
| `asyncio.to_thread` (32 llamadas / 20 ficheros) | `generation/rag/estimator.py`, `task_hours.py`, `generation/agentic/estimation_graph/*`, … |
| Fan-out sin límite | `generation/rag/task_hours.py:279` |
| Rate limits por endpoint | `app/api/rag_estimation.py`, `retrieval.py`, `graph_estimation.py`, … |
| Timeouts del cliente Node | `business-backend/src/config.js` |
| Readiness (dependencias, no LLM) | `app/api/health.py` |
