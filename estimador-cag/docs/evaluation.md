# Evaluación y monitorización en producción

> Cómo medir que el sistema desplegado estima bien — y cuánto cuesta cada
> respuesta — con un golden set, un harness de evaluación y un dashboard de
> señales. La Sesión 16.

## Qué es cada cosa y para qué

Tras la S15 el sistema está desplegado y reproducible, pero opera a ciegas: el
healthcheck dice que el proceso vive; no dice que el sistema *estime bien*. La
S16 lo pone bajo medición con tres piezas complementarias:

| Pieza | Ubicación | Responde a |
| --- | --- | --- |
| **Golden set** | `ai-service/eval/golden_set.json` | "¿qué es una buena respuesta?" — la vara de medir |
| **Harness** | `ai-service/eval/run_eval.py` | "¿el sistema acierta, falla o alucina?" — cuando lo lanzas |
| **Dashboard** | `ai-service/eval/dashboard.py` | "¿qué pasa en producción todo el rato?" — latencia, coste, errores |

El golden set y el harness son la **prueba de laboratorio** (deliberada, contra el
servicio desplegado); el dashboard es el **monitor de constantes vitales** (leído
de los logs que el servicio ya emite). Se complementan: uno mide la calidad cuando
vosotros lanzáis la evaluación, el otro mide el estado del sistema de forma
continua.

### Evaluar no es testear

La distinción que gobierna la sesión:

| | Tests (`pytest`) | Evals S11 (`evals/`) | Eval S16 (`eval/`) + dashboard |
| --- | --- | --- | --- |
| LLM | Mockeado (`FakeWrapper`) | Real, en proceso (`TestClient`) | Real, contra el servicio desplegado |
| Qué mide | Correctitud del código | Calidad del pipeline (S11) | Acierto + abstención + coste del sistema vivo |
| Contrato | Unitario | EUR/semanas/fases (actor/ACB) | Días-ingeniero grounded + citas |
| Coste | Ninguno | Tokens (deliberado) | Tokens (deliberado) |
| Cadencia | Cada commit (CI) | Manual | Deliberada, contra producción |
| Salida | Verde/rojo | Informe de métricas | Report versionado + panel |

`eval/` (S16) convive con `evals/` (S11) y no lo sustituye: contratos, contextos
de ejecución y cadencias distintos. La confusión entre los dos es justo lo que
esta sesión quiere desmontar.

## El golden set

`ai-service/eval/golden_set.json` tiene 6 casos, cada uno con la transcripción de
entrada, la estimación esperada en días-ingeniero y un **rango aceptable** (una
estimación no es una cifra exacta, sino un intervalo razonable):

- 5 casos de estimación repartidos por dificultad — fácil con precedente denso
  (ecommerce), medios (healthcare, finance), uno **deliberadamente fino**
  (industrial, n=3) y uno de **borde** que atraviesa dos sectores (finance +
  ecommerce) para comprobar que la recuperación compone precedentes en vez de
  anclarse en uno.
- 1 caso de **abstención** (`case-006`, aviónica DO-178C): el dominio no está en
  ninguno de los cuatro sectores del corpus. La respuesta correcta no es un
  número — es que el sistema reconozca que no tiene datos suficientes. Mide la
  **seguridad** del sistema, no su acierto.

Los valores esperados derivan de las estadísticas reales del corpus
(`data/budgets_sample.json`); cada `notes` cita las suyas para que el criterio sea
auditable. La abstención se expresa en el contrato del servicio:
`confidence == "insufficient"` **y** `total_engineer_days` en `None` — invariante
que `grounding.is_coherent_estimate` defiende desde la S11.

## Cómo lanzar la evaluación

El harness llama al servicio IA desplegado. Desde la S15 el servicio IA no publica
puertos, así que corre **dentro del perímetro** (o desde el host con el override
de desarrollo):

```bash
cd ai-service

# Humo barato del propio harness: 1 caso, ~1 llamada al modelo
uv run python eval/run_eval.py --limit 1 --base-url http://localhost:8000

# Solo el caso de abstención (mide la seguridad)
uv run python eval/run_eval.py --case case-006-avionics-certification-no-precedent

# El set completo (throttle de 8 llamadas/min bajo el rate limit de 10/min)
uv run python eval/run_eval.py --base-url http://localhost:8000

# Dentro del contenedor (compose estricto, sin puerto publicado)
docker compose exec ai-service python eval/run_eval.py
```

Autenticación: el harness lee `AI_SERVICE_TOKEN` (capa 1, S15) y
`ESTIMATE_API_KEY` (capa 2, S9) del **entorno** — nunca hardcodeadas:

```bash
set -a; source .env; set +a   # para tenerlas en el shell
```

Dos detalles deliberados: el harness **no envía `idempotency_key`** (enviarla
devolvería la estimación cacheada de una ejecución anterior y medirías la caché,
no el modelo) y usa un timeout de 120 s (el pipeline completo hace varias llamadas
LLM; el 504 del S9 existe por algo).

### Cómo leer el report

Cada ejecución guarda un `report-<timestamp>.json` en `ai-service/eval/reports/`.
Esa serie temporal es lo que permite detectar degradaciones. Métricas principales:

- **`within_range_rate`** — fracción de estimaciones que caen en el rango
  aceptable. Es la tasa de acierto.
- **`mean_absolute_error`** — error medio en días frente a lo esperado. Dice
  cuánto falla, no solo si falla.
- **`abstention_correct`** — si el sistema abstuvo correctamente en los casos sin
  datos. Es la señal de seguridad.
- **`mean_latency_ms`** — latencia media por petición.
- **`citation_validity_rate`** — toda línea grounded cita fuentes y ninguna otra
  inventa una (el contrato S11 comprobado desde fuera).

El exit code es 0 solo si todos los casos pasan, de modo que el mismo fichero
podrá cablearse como gate deliberado sin reescribirlo. **Nunca corre en CI**: gasta
tokens y es no-determinista. Un informe con `within_range_rate` al 100% y latencias
de tres dígitos es la firma de que has medido la caché, no el modelo.

## El dashboard de producción

El panel mínimo: **latencia media y p95, coste por petición y tasa de error**, leídos
de los logs estructurados del servicio IA. Sin agente, sin collector, sin servicio
externo:

```bash
cd ai-service

# Del log en vivo (stack local)
docker compose logs --no-log-prefix ai-service | \
  uv run python eval/dashboard.py --html eval/reports/dashboard.html

# De un fichero (p. ej. traído de la instancia EC2)
uv run python eval/dashboard.py --log-file ai.log \
  --json eval/reports/dashboard.json --html eval/reports/dashboard.html
```

El dashboard parsea el evento `request_completed` que el servicio emite por
petición — `request_id`, `status`, `latency_ms`, `llm_calls`, `prompt_tokens`,
`completion_tokens` y `cost_usd` (6 decimales, un modelo barato puede costar menos
de una milésima de céntimo). El parser es **tolerante**: líneas de acceso de
uvicorn, salida de Alembic o un traceback suelto se saltan, nunca son fatales.

**Lo que NO muestra, a propósito:**

- Las sondas `/health` y `/health/ready` (se llaman cada 30 s): contadas serían la
  mayoría de las filas y "el p95 del servicio" sería el p95 de un liveness. El
  middleware no emite el evento para ellas (`_METRICS_EXEMPT_PATHS` en
  `app/main.py`).
- Las llamadas LLM que bypassean `LLMWrapper` (p. ej. el agente de la S12 si
  conduce el API crudo a mano): sus tokens no llegan al acumulador, así que
  aparecen con coste 0 — un **punto ciego conocido**, no un almuerzo gratis.

El artefacto de la sesión es el panel autocontenido; Logfire sigue cableado desde
la S13 como complemento para trazas distribuidas.

## Para añadir un caso al golden set

1. Añade un objeto a `eval/golden_set.json` con `id` único, `transcript`
   (≥100 chars), `difficulty` y `expect_abstention`.
2. Para un caso de estimación, fija `expected_engineer_days` y `acceptable_range`
   con criterio (generoso: cazar regresiones, no clavar cifras) y documenta el
   porqué en `notes`.
3. Para un caso de abstención, `expect_abstention: true` y `expected_engineer_days:
   null`.
4. Valida con `uv run python eval/run_eval.py --case <id>` antes de correr el set.

No ajustes los rangos a lo que el modelo responde para que el informe salga verde:
el golden set es la vara, no el modelo.
