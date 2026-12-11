# Spec — Proyecto 9: Containerización como microservicios: compose estricto, red interna y token de servicio (Sesión 15)

## Objetivo

Hasta la Sesión 14 el Proyecto 2 ya arrancaba entero con `docker compose up` — `api`, `ui`, `cliente-web`,
`postgres`, `estimator-postgres` y `redis` con healthchecks desde la Sesión 06 — pero lo hacía con la postura
de un entorno de desarrollo cómodo: **todo publicado al host** (la API en el 8000, las dos bases de datos en
el 5432 y el 5433, Redis en el 6379, RedisInsight en el 8001), **credenciales hardcodeadas** en el
`docker-compose.yml` (`estimator:estimator` a la vista) y **cero autenticación servicio-a-servicio** más allá
del `X-API-Key` por router de la Sesión 9. Eso vale para desarrollar; no es desplegable.

Esta sesión endurece la frontera. No se containeriza desde cero (ya estaba): se pasa del compose de
desarrollo al **compose estricto** que irá a cloud, con tres propiedades que hoy no existen:

1. **Un único punto de entrada público**: el backend de negocio (`business-backend`, renombrado a
   `business-backend`) publica el 3000 y nada más. El servicio IA y las bases de datos **no llevan
   `ports:`** — solo son alcanzables por nombre de servicio dentro de la red interna de compose.
2. **Autenticación servicio-a-servicio**: un `X-Service-Token` compartido protege toda la superficie del
   servicio IA (salvo `/health` y `/docs`). Estar dentro de la red interna deja de ser credencial.
3. **Credenciales por `.env`**: ni un usuario/contraseña de base de datos escrito en el compose; el
   `.env.example` documentado es la única plantilla, sin valores reales.

Y una cuarta, transversal: la **nomenclatura de la academia** (`ai-service`, `business-backend`,
`vector-db`), que hasta ahora vivía en los enunciados y no en el repo. Renombrar los servicios obliga a
actualizar ~60 ficheros de documentación y docstrings que referencian los nombres viejos — y esa
actualización **es parte del entregable**, no una ocurrencia posterior.

Al terminar tendrás:

- Un `docker-compose.yml` estricto con la topología del enunciado: `business-backend` (Node/Express+EJS,
  único `ports:`), `ai-service` (FastAPI, interno), `postgres` (relacional, del backend de negocio),
  `vector-db` (pgvector, del servicio IA) y `redis` (Redis Stack, cachés CAG — la quinta pieza que el
  enunciado no modela y este repo arrastra desde la S3/S4). Todos con healthcheck y `depends_on:
  condition: service_healthy`.
- Un `docker-compose.dev.yml` (override) que devuelve lo que el estricto quita a propósito: los puertos de
  depuración (8000 de la API, 8501 de la UI Streamlit, 5432/5433 de las BDs, 6379/8001 de Redis), bind
  mounts del código y hot reload. El estricto es el entregable; el override es una comodidad local.
- El middleware `X-Service-Token` en el servicio IA (capa 1) conviviendo con el `X-API-Key` por router de
  S9 (capa 2: qué puede hacer quien ya entró), y todos los clientes HTTP de `business-backend` enviándolo.
- Un `GET /health` en el backend de negocio (liveness barato que no toca el servicio IA), para que compose
  pueda marcarlo healthy.
- El `.env.example` con la sección de la Sesión 15: `AI_SERVICE_TOKEN`, credenciales de las dos bases, y
  las URLs internas documentadas.
- `docs/deployment-local.md` con el comando de arranque y las **cinco comprobaciones** del enunciado.
- La documentación del repo entera — README, `docs/`, `arquitectura-actual.md`, specs históricos y
  docstrings de `scripts/` — actualizada a la nomenclatura nueva, **in situ**, sin dejar comandos muertos.

> **Alcance estricto.** Esta sesión no toca una línea de lógica de negocio: ni el pipeline RAG, ni los
> grafos de S13/S14, ni el wizard, ni los corpus. Toca infraestructura (compose, Dockerfiles solo si hace
> falta), la frontera de seguridad del servicio IA y documentación. El despliegue en cloud es el directo;
> aquí se prepara el terreno para que ese directo sea un `docker compose up` en otra máquina.

## Reconciliación con el repo

El punto de partida es `main` con la Sesión 14 cerrada: supervisor multi-agente, checkpointer compartido,
UI de bandeja de revisión. El stack ya corre entero con compose desde la S6, con `alembic upgrade head` al
arrancar el servicio `api` y volúmenes para las dos bases. El repo de referencia
(`LIDR-academy-temp/ai-engineering`, rama `session_15`) sirve de **guía de alcance**, no de plantilla: de
él se toman la forma del compose estricto con su diagrama de frontera, la disciplina del override de
desarrollo y el token de servicio como middleware global con `/health` exento. Su estructura Rails
(`business-backend/` con `bin/dev`), su Qdrant-que-es-pgvector y su reorganización de carpetas no se
copian. Todo lo que sigue se diseña sobre los contratos y convenciones de este repo.

**Decisiones estructurales propias:**

- **Rename de servicios Y de carpetas: cada servicio es una carpeta autocontenida.** `api` →
  `ai-service`, `cliente-web` → `business-backend`, `estimator-postgres` → `vector-db`. `postgres`,
  `redis` y `ui` mantienen su nombre (el enunciado no les da otro y `postgres` ya ES el nombre que el
  enunciado usa para la relacional). Para que carpeta y servicio sean coherentes, **el proyecto Python
  entero se mueve a `ai-service/`** (el Dockerfile del servicio IA pasa a `ai-service/Dockerfile` con
  build context `./ai-service`) y **`cliente-web/` se renombra a `business-backend/`**. El `.env` sigue
  siendo único y compartido en la raíz del repo (compose lo interpola y el servicio IA lo lee desde ahí),
  así que `app/config.py` resuelve el `.env` un nivel por encima de `BASE_DIR`. El rename es de **servicio
  DNS dentro de compose** (`AI_SERVICE_URL: http://ai-service:8000`) y de **estructura de carpetas** que
  lo refleja.
- **La identidad del proyecto se mantiene: `estimador-cag`.** El directorio, el título del README y el
  `LOGFIRE_SERVICE_NAME` siguen igual; los `container_name` conservan el prefijo (`estimador-cag-ai-service`,
  `estimador-cag-business-backend`, `estimador-cag-vector-db`). La nomenclatura de la academia nombra
  **roles** (servicio IA, backend de negocio); la identidad del repo nombra el **producto**. No chocan.
- **El volumen `estimator_postgres_data` NO se renombra**, aunque el servicio pase a llamarse
  `vector-db`. Renombrar la clave del volumen crearía un volumen **vacío** y habría que re-ingestar el
  corpus: los embeddings ya están pagados. El compose nuevo referencia el volumen viejo con un comentario
  que lo explica — igual que hace el repo de referencia, y por la misma razón.
- **La BBDD vectorial es pgvector sobre Postgres**, el motor que el proyecto usa desde la S6/S8 — el
  enunciado lo permite explícitamente ("si usas pgvector, la BBDD vectorial y la relacional pueden ser el
  mismo contenedor"). Aquí **no** son el mismo contenedor: `postgres` (negocio, `estimator_web`) y
  `vector-db` (servicio IA, `estimator`) siguen separados, decisión tomada en la S6 y documentada entonces.
  El enunciado propone un solo Postgres; mezclar las dos bases sería deshacer una decisión de aislamiento
  anterior. Se documenta la divergencia y sigue adelante.
- **Quinta pieza: Redis Stack.** El enunciado modela cuatro servicios; este repo necesita cinco porque las
  cachés CAG (exacta + semántica con RediSearch) viven en Redis desde la S4. Sin `ports:`, igual que el
  resto de piezas internas.
- **La UI Streamlit (`ui`) se muda al override de desarrollo.** El enunciado dice que el backend de
  negocio es el único punto de entrada público; la UI de la S3 es un segundo frontend host-facing que no
  cabe en esa frase. En el compose estricto desaparece (no se levanta); en el `docker-compose.dev.yml`
  vuelve con su 8501, porque seguir depurándola en local es legítimo. El wizard de `business-backend` es la UI
  de cara al mundo.
- **`X-Service-Token` como capa 1, `X-API-Key` como capa 2.** El enunciado pide un token de servicio; el
  repo ya tiene API keys por router desde la S9. No se sustituyen: el token contesta "**quién** eres"
  (solo el backend de negocio entra), la API key contesta "**qué** puedes hacer" (retrieval barato vs
  estimación cara). El middleware es global (toda la superficie salvo exentos); las dependencias por
  router de S9 no se tocan. Diferencia deliberada con la postura S9: si `AI_SERVICE_TOKEN` está **vacío,
  el middleware queda desactivado** (con un warning ruidoso al arrancar), porque el servicio IA debe poder
  levantarse en local y en tests sin token; las API keys de S9 mantienen su postura (vacía ⇒ 401, no hay
  modo abierto accidental en producción).
- **El `/health` del servicio IA ya existe y se reutiliza tal cual** (`app/main.py`): responde
  `{"status": "ok", "llm_configured": ...}` sin llamar al LLM — barato, como exige el healthcheck. No se
  añade nada. Lo que falta es el del **backend de negocio**: un `GET /health` en Express que devuelva
  `{"status": "ok"}` sin tocar ni la base ni el servicio IA. Liveness puro; la comprobación de que la
  cadena entera funciona la hace la comprobación 4 del documento de despliegue, no el healthcheck.
- **Variables de entorno: nombres nuestros.** El enunciado propone `LLM_API_KEY`, `AI_SERVICE_URL`,
  `AI_SERVICE_PORT`; el repo ya tiene `OPEN_AI_KEY` / `ANTHROPIC_API_KEY` (S2) y `ESTIMATOR_API_BASE_URL`
  (S3, la variable que `business-backend/src/config.js` lee). No se renombran: se añade solo lo nuevo
  (`AI_SERVICE_TOKEN`, `POSTGRES_*`, `VECTOR_DB_*`) y el valor de `ESTIMATOR_API_BASE_URL` pasa a
  `http://ai-service:8000` dentro del compose. Menos rotura, misma semántica.
- **Los Dockerfiles no se tocan** salvo necesidad puntual: el de `ai-service/` (multi-stage con uv,
  usuario no root, ya cumple el patrón del enunciado mejor que el ejemplo del propio enunciado) y el de
  `business-backend/` (node:22-alpine, `npm ci --omit=dev`). Esta sesión es de **orquestación** y
  **estructura de carpetas**, no de imágenes.
- **El perfil `test` sigue en el compose estricto.** No publica puertos y no arranca con `up`; es la vía
  de `docker compose run --rm test` para CI. Moverlo al override lo escondería del pipeline.

**Material tomado del repo de referencia:** nada de código. La forma del compose estricto con el diagrama
de frontera y sus comentarios de "no añadas `ports:` aquí", la disciplina del override de desarrollo (y su
aviso de que no es la referencia de producción), y el patrón del token de servicio como middleware global
con `/health` exento y aviso de generación (`openssl rand -hex 32`). Ideas, reescritas sobre los nombres,
stacks y contratos de este repo.

**Lo que se escribe propio** (y por qué no vale copiarlo de la referencia): todo — el rename sobre un
compose vivo con seis servicios, la convivencia token + API keys por capas, el `/health` de Express, la
migración de la UI Streamlit al override, la conservación del volumen con el nombre viejo, y la
actualización documental masiva (la referencia no tiene ni la mitad de histórico que actualizar).

### Piezas que se reutilizan

- `docker-compose.yml` — la base entera: servicios, healthchecks, `depends_on`, el `command` con `alembic
  upgrade head` del servicio IA, los volúmenes. Se edita encima; no se reescribe desde cero.
- `ai-service/Dockerfile` y `business-backend/Dockerfile` — intactos. Ya son contenedores autocontenidos con
  usuario no root y dependencias cacheadas por capas.
- `app/main.py` — el endpoint `/health` (S2) y el patrón de middleware `@app.middleware("http")` del
  `request_context` (ahí se registra el nuevo, junto al comentario de ordenación de Logfire).
- `app/api/security.py` — el patrón `_check_key` con `secrets.compare_digest` y la postura de secretos de
  S9; el middleware del token replica la disciplina.
- `business-backend/src/config.js` — el punto único donde se leen las variables de entorno del proceso; aquí
  entra `AI_SERVICE_TOKEN`.
- `business-backend/src/*Client.js` — los ocho clientes HTTP contra el servicio IA (`estimatorClient`,
  `ragEstimationClient`, `agentEstimationClient`, `graphEstimationClient`, `supervisorEstimationClient`,
  `ingestionClient`, `corpusIndexClient`, `embeddingsClient`): todos reciben la cabecera nueva por el mismo
  helper.
- `.env.example` — la convención de secciones comentadas por sesión; la S15 añade la suya.
- `docs/` y `specs/` — el histórico que se actualiza in situ (Paso 7): el mapa de qué fichero referencia
  qué nombre viejo ya está inventariado en esta spec.

## Requisitos para el ejercicio

- Proyecto de la Sesión 14 en verde:

  ```bash
  uv run pytest
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy app frontend
  cd business-backend && npm test
  ```

- Docker y Docker Compose instalados:

  ```bash
  docker --version
  docker compose version
  ```

- Stack de la S14 levantado y corpus ingerido (se va a verificar que el rename **no** pierde los datos):

  ```bash
  docker compose up -d --build
  docker compose run --rm api python scripts/query_examples.py
  docker compose run --rm api python scripts/build_task_corpus.py --ingest
  docker compose exec estimator-postgres psql -U estimator -d estimator \
    -c "SELECT count(*) FROM chunks;"
  ```

  Anota ese `count(*)`: es el número que el volumen debe conservar tras el rename. Los embeddings ya
  pagados son exactamente lo que la clave del volumen `estimator_postgres_data` protege.

- `.env` local con `OPEN_AI_KEY` (o el proveedor que uses) relleno. El token de servicio se genera en el
  Paso 4 con `openssl rand -hex 32`.

- **Sin dependencias nuevas**: ni en `pyproject.toml` ni en `business-backend/package.json`. El middleware usa
  la stdlib (`secrets`) y lo que FastAPI ya trae.

## Lo que entra y lo que no entra

**Entra:**

- `docker-compose.yml` reescrito como **compose estricto**: rename de los tres servicios, `container_name`
  con prefijo `estimador-cag-`, solo `business-backend` con `ports:` (`3000:3000`), credenciales
  parametrizadas por `${POSTGRES_*}` / `${VECTOR_DB_*}`, healthchecks en los cinco servicios (el nuevo
  `/health` de Express para `business-backend`), `depends_on: service_healthy` en toda la cadena, y los
  volúmenes existentes **sin renombrar**.
- `docker-compose.dev.yml` (nuevo): override que publica 8000/8501/5432/5433/6379/8001, bind mounts del
  código de ambos servicios, `--reload` en uvicorn y `node --watch` en el backend de negocio, y el
  servicio `ui` (Streamlit) que desaparece del estricto.
- `app/config.py`: `ai_service_token: SecretStr | None = None` con su comentario de sección.
- El middleware `X-Service-Token` (en `app/api/security.py` la función de verificación; registrado en
  `app/main.py` junto al `request_context`): compara con `secrets.compare_digest`, responde 401 con JSON,
  exime `/health`, `/docs`, `/redoc` y `/openapi.json`, y queda desactivado (con warning al arranque) si
  el setting está vacío.
- `business-backend`: `GET /health` en Express (liveness puro), lectura de `AI_SERVICE_TOKEN` en `config.js`,
  y un helper compartido de cabeceras que todos los clientes HTTP usan para enviar `X-Service-Token`.
- `.env.example`: sección "Sesión 15" con `AI_SERVICE_TOKEN=change-me`, `POSTGRES_USER` /
  `POSTGRES_PASSWORD` / `POSTGRES_DB`, `VECTOR_DB_USER` / `VECTOR_DB_PASSWORD` / `VECTOR_DB_NAME`, y las
  URLs internas documentadas (`ESTIMATOR_API_BASE_URL=http://ai-service:8000` dentro de compose).
- `docs/deployment-local.md`: comando de arranque y las cinco comprobaciones del enunciado, adaptadas.
- Tests: `tests/test_service_token.py` (middleware: sin token ⇒ 401, token malo ⇒ 401, token bueno ⇒ 200,
  exentos accesibles sin token, setting vacío ⇒ desactivado) y `business-backend/test/serviceToken.test.js`
  (los clientes envían la cabecera).
- **Paso 7 entero**: actualización de documentación y docstrings a la nomenclatura nueva (inventario
  abajo).

**No entra:**

- **Despliegue en cloud**: ningún provider, ningún registro de imágenes, ningún TLS/terminador, ningún
  secreto gestionado. Es el directo. Aquí el compose estricto es "cloud-ready", nada más.
- **Qdrant, Chroma ni un tercer Postgres**: la BBDD vectorial sigue siendo pgvector en su contenedor
  propio. Tampoco se fusionan `postgres` y `vector-db` en uno.
- **Renombrar el directorio `estimador-cag/`, el título del README ni `LOGFIRE_SERVICE_NAME`**: la
  identidad del producto se mantiene; solo se reorganizan las carpetas de los servicios.
- **Renombrar volúmenes**: `postgres_data` y `estimator_postgres_data` se conservan con su clave
  histórica. `docker compose down -v` pierde el corpus; eso se documenta como lo que es.
- **Cambios de lógica de negocio**: ni RAG, ni grafos, ni wizard, ni corpus, ni migraciones Alembic
  nuevas, ni los Dockerfiles.
- **Auth del backend de negocio hacia el usuario final** (login, sesiones de usuario, rate limit nuevo):
  el `X-Service-Token` es servicio-a-servicio; el 3000 público sigue siendo el wizard de siempre.
- **CI/CD**: el perfil `test` del compose se queda como está; automatizarlo es otra sesión.

## Ejercicio paso a paso

### Paso 0 — Mapa del rename y settings

La tabla canónica del rename (se usa en el Paso 7 y conviene tenerla delante desde el minuto cero):

| Antes (S6–S14)          | Desde S15                     | `container_name` nuevo                 |
| ------------------------ | ----------------------------- | -------------------------------------- |
| `api`                    | `ai-service`                  | `estimador-cag-ai-service`             |
| `cliente-web`            | `business-backend`            | `estimador-cag-business-backend`       |
| `estimator-postgres`     | `vector-db`                   | `estimador-cag-vector-db`              |
| `postgres`               | `postgres`                    | `estimador-cag-postgres`               |
| `redis`                  | `redis`                       | `estimador-cag-redis`                  |
| `ui`                     | `ui` (solo override de dev)   | `estimador-cag-ui`                     |

Puertos publicados al host:

| Puerto | Estricto | Override dev | Por qué en dev                                    |
| ------ | -------- | ------------ | ------------------------------------------------- |
| 3000   | sí       | sí          | Único punto de entrada público, siempre.          |
| 8000   | no       | sí          | `httpie`/curl directos y `/docs` (Swagger).       |
| 8501   | no       | sí          | UI Streamlit de la S3.                            |
| 5432   | no       | sí          | psql contra la base de negocio.                   |
| 5433   | no       | sí          | psql contra pgvector (puerto histórico S6).       |
| 6379   | no       | sí          | `redis-cli` y depuración de cachés.               |
| 8001   | no       | sí          | RedisInsight (caché semántica).                   |

En `app/config.py`, junto a las API keys de S9:

```python
# --- Sesión 15 — autenticación servicio-a-servicio --------------------------
# Token compartido backend de negocio -> servicio IA, cabecera `X-Service-Token`.
# Capa 1 (quién entra); las API keys de S9 son la capa 2 (qué puede hacer).
# Vacío => el middleware queda DESACTIVADO (útil en local y tests); el arranque
# registra un warning para que un despliegue sin token no pase desapercibido.
ai_service_token: SecretStr | None = None
```

### Paso 1 — Compose estricto

Reescribe `docker-compose.yml` sobre el existente. La topología y la frontera:

```text
                 host :3000
                    │
                    ▼
          business-backend ──────► ai-service ──────► vector-db  (pgvector)
           (Node/Express)    red     (FastAPI)   red       │
                │            interna            └─────────► redis  (cachés CAG)
                ▼
            postgres  (relacional, estimator_web)
```

Los cambios, servicio a servicio:

- **`business-backend`** (antes `cliente-web`): `build: ./business-backend`,
  `ports: ["${WEB_PORT:-3000}:3000"]` — el único `ports:` del fichero —, `DATABASE_URL:
  postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}`,
  `ESTIMATOR_API_BASE_URL: http://ai-service:8000`, `AI_SERVICE_TOKEN: ${AI_SERVICE_TOKEN}` y el resto
  de variables RAG de S9/S10 tal cual. `depends_on` de `postgres` y `ai-service` con
  `condition: service_healthy` (hoy el `api` es `service_started`: se endurece). Healthcheck nuevo:

  ```yaml
  healthcheck:
    # node:22-alpine no trae curl ni wget usables; fetch es global en Node 18+.
    test: ["CMD", "node", "-e", "fetch('http://localhost:3000/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]
    interval: 30s
    timeout: 5s
    retries: 3
    start_period: 15s
  ```

- **`ai-service`** (antes `api`): mismo `build` (`./ai-service`, `target: runtime`), mismo `command` con
  `alembic upgrade head && uvicorn ...`, `env_file: .env` y las dos sobreescrituras de entorno que ya
  tenía, con el host nuevo: `REDIS_URL: redis://redis:6379` y `DATABASE_URL:
  postgresql+psycopg://${VECTOR_DB_USER}:${VECTOR_DB_PASSWORD}@vector-db:5432/${VECTOR_DB_NAME}`.
  **Sin `ports:`**, con un comentario que diga por qué (es la propiedad que verifica la comprobación 3).
  El healthcheck de urllib se mantiene. `depends_on`: `redis` y `vector-db`, healthy.

- **`postgres`**: credenciales por `${POSTGRES_USER}` / `${POSTGRES_PASSWORD}` / `${POSTGRES_DB}` (con
  los defaults actuales `estimator`/`estimator`/`estimator_web` como fallback del `${VAR:-default}`, para
  que un `.env` viejo no rompa el arranque). **Sin `ports:`**. Volumen `postgres_data` sin tocar.

- **`vector-db`** (antes `estimator-postgres`): imagen `pgvector/pgvector:pg16`, el tuning HNSW de la S8
  (`shm_size`, `shared_buffers`, ...) intacto, credenciales por `${VECTOR_DB_*}`, **sin `ports:`**, y el
  volumen con su clave histórica:

  ```yaml
  volumes:
    # OJO: la clave sigue siendo `estimator_postgres_data` aunque el servicio se
    # llame ahora vector-db. Renombrarla crearía un volumen VACÍO y habría que
    # re-ingestar el corpus (embeddings ya pagados).
    - estimator_postgres_data:/var/lib/postgresql/data
  ```

- **`redis`**: igual que hoy (Redis Stack, healthcheck `redis-cli ping`), **sin `ports:`**.

- **`test`** (perfil): igual que hoy, referenciando el nuevo nombre solo si su `build` lo necesitara (no
  lo necesita: compila desde la raíz).

- **`ui`**: **se elimina del fichero**. Pasa al override (Paso 3).

Cabecera del fichero con el diagrama de topología y las instrucciones de arranque, al estilo del repo de
referencia pero con nuestros servicios:

```yaml
# =============================================================================
# estimador-cag — orquestación estricta (Sesión 15)
# =============================================================================
#     cp .env.example .env      # rellena OPEN_AI_KEY y AI_SERVICE_TOKEN
#     docker compose up --build
#
# business-backend es el ÚNICO servicio con `ports:`. El servicio IA y las
# bases de datos no publican nada al host: solo son alcanzables por nombre de
# servicio dentro de la red interna de compose. Para depurar contra el 8000
# desde el host, usa el override de desarrollo:
#
#     docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

Verifica con `docker compose config` que interpola sin errores antes de levantar nada.

### Paso 2 — `/health` del backend de negocio

En `business-backend/src/app.js` (o donde se monten las rutas de la app Express), una ruta `GET /health` que
devuelva `{"status": "ok"}`. Nada más: sin tocar Postgres, sin tocar el servicio IA, sin auth. Es
liveness para el healthcheck de compose del Paso 1; la cadena entera la verifica la comprobación 4 del
documento de despliegue. Mismo criterio que el `/health` del servicio IA desde la S2: barato y sin LLM.

### Paso 3 — Override de desarrollo

`docker-compose.dev.yml`, nuevo, en la raíz. Devuelve exactamente lo que el estricto quita a propósito:

```yaml
# =============================================================================
# Override de DESARROLLO (Sesión 15)
# =============================================================================
#     docker compose -f docker-compose.yml -f docker-compose.dev.yml up
#
# Devuelve lo que el compose estricto quita a propósito: puertos publicados,
# bind mounts y hot reload. Este fichero NO es la referencia de despliegue:
# publica puertos que en producción serían un agujero (pgvector y el servicio
# IA expuestos al host). El entregable es docker-compose.yml.

services:
  business-backend:
    volumes:
      - ./business-backend/src:/app/src
      - ./business-backend/views:/app/views
      - ./business-backend/public:/app/public
      - ./business-backend/migrations:/app/migrations
    command: ["node", "--watch", "src/server.js"]

  ai-service:
    ports:
      # SOLO en desarrollo: la comprobación 3 de docs/deployment-local.md
      # verifica que este puerto NO existe en el compose estricto.
      - "8000:8000"
    volumes:
      - ./ai-service/app:/app/app
      - ./ai-service/frontend:/app/frontend
      - ./ai-service/tests:/app/tests
      - ./ai-service/data:/app/data
      - ./ai-service/scripts:/app/scripts
      - ./ai-service/alembic:/app/alembic
      - ./ai-service/alembic.ini:/app/alembic.ini
    command:
      ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload"]

  ui:
    # La UI Streamlit vive SOLO aquí: el backend de negocio es el único punto
    # de entrada público del compose estricto.
    build:
      context: ./ai-service
      target: runtime
    image: estimador-cag:latest
    env_file:
      - .env
    environment:
      API_BASE_URL: http://ai-service:8000
    depends_on:
      ai-service:
        condition: service_healthy
    command:
      [
        "streamlit",
        "run",
        "frontend/streamlit_app.py",
        "--server.address=0.0.0.0",
        "--server.port=8501",
        "--server.headless=true",
      ]
    ports:
      - "${UI_PORT:-8501}:8501"

  postgres:
    ports:
      - "${POSTGRES_PORT:-5432}:5432"

  vector-db:
    ports:
      # 5433: el puerto histórico del proyecto para la base con pgvector.
      - "${ESTIMATOR_POSTGRES_PORT:-5433}:5432"

  redis:
    ports:
      - "${REDIS_PORT:-6379}:6379"
      - "${REDISINSIGHT_PORT:-8001}:8001" # RedisInsight (caché semántica)
```

Dos notas: (1) `node --watch` reinicia el servidor al guardar; si prefieres el comportamiento actual sin
reload, deja el `command` fuera — pero los mounts sí, porque son los que permiten reconstruir barato. (2)
`docker compose down` con override activo limpia igual; el orden de los `-f` solo afecta a qué fichero
manda en los valores solapados.

### Paso 4 — Middleware `X-Service-Token` en el servicio IA

La verificación, en `app/api/security.py`, junto a las de S9 y con la misma disciplina:

```python
# --- Sesión 15 — token de servicio (capa 1) ---------------------------------
# El backend de negocio se autentica contra el servicio IA con una cabecera
# compartida. Estar en la red interna de compose NO es credencial: si un
# tercer contenedor entra en la red, sin token no llega a ningún endpoint
# (salvo /health y /docs, exentos para que el healthcheck y la documentación
# funcionen). Las API keys de S9 siguen siendo la capa 2 (qué puede hacer).
_SERVICE_TOKEN_EXEMPT_PATHS = frozenset({"/health", "/docs", "/redoc", "/openapi.json"})


async def verify_service_token(request: Request, call_next):
    """Middleware: exige X-Service-Token en toda la superficie salvo exentos.

    Si AI_SERVICE_TOKEN está vacío el middleware queda desactivado (local y
    tests) — el arranque registra un warning para que no pase inadvertido.
    """
    expected = reveal_secret(settings.ai_service_token)
    if not expected:
        return await call_next(request)
    if request.url.path in _SERVICE_TOKEN_EXEMPT_PATHS:
        return await call_next(request)
    provided = request.headers.get("X-Service-Token")
    if not provided or not secrets.compare_digest(provided, expected):
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Token de servicio inválido o ausente."},
        )
    return await call_next(request)
```

Y el registro en `app/main.py`, **junto al `request_context`** y respetando el comentario que ya existe
sobre la ordenación de middlewares con Logfire (los `@app.middleware("http")` se apilan en orden de
declaración; el del token se declara inmediatamente después del `request_context` para que el 401 también
llegue con `X-Request-ID`):

```python
app.middleware("http")(verify_service_token)
```

Además, en el lifespan: si `settings.ai_service_token` está vacío, `log.warning("service_token.disabled",
hint="set AI_SERVICE_TOKEN in production")`. Un despliegue sin token debe ser ruidoso, aunque funcione.

Detalle deliberado: se usa `secrets.compare_digest`, no `==`, por la misma razón que en `_check_key` —
comparación en tiempo constante. Y el 401 devuelve `JSONResponse` con la misma forma de `detail` que
FastAPI usa en las excepciones, para que `readDetail` de `business-backend` lo parsee sin cambios.

### Paso 5 — El backend de negocio envía el token

En `business-backend/src/config.js`:

```js
export function createConfig(env = process.env) {
  return {
    // ...
    aiServiceToken: env.AI_SERVICE_TOKEN || "",
    // ...
  };
}
```

Y un helper compartido — `business-backend/src/apiHeaders.js` — que todos los clientes usan:

```js
// Cabeceras comunes de toda llamada al servicio IA. El token de servicio es
// la capa 1 (quiénes somos); cada router añade su X-API-Key (capa 2) encima.
export function buildApiHeaders({ serviceToken, extra = {} } = {}) {
  return {
    "Content-Type": "application/json",
    ...(serviceToken ? { "X-Service-Token": serviceToken } : {}),
    ...extra,
  };
}
```

Los ocho clientes (`estimatorClient`, `ragEstimationClient`, `agentEstimationClient`,
`graphEstimationClient`, `supervisorEstimationClient`, `ingestionClient`, `corpusIndexClient`,
`embeddingsClient`) reciben el token por constructor (desde `server.js`, que ya construye todo desde
`config`) y lo añaden en su método privado de request — mismo patrón que hoy usan cuatro de ellos para
`X-API-Key`, generalizado. Sin token configurado, la cabecera no se envía: en local con el middleware
desactivado todo sigue funcionando.

`docker-compose.yml` ya pasa `AI_SERVICE_TOKEN: ${AI_SERVICE_TOKEN}` al `business-backend` (Paso 1).

### Paso 6 — `.env.example`

Añade la sección (y actualiza los comentarios de `DATABASE_URL` y `ESTIMATOR_API_BASE_URL`, que
mencionan `estimator-postgres` y `api`):

```dotenv
# --- Sesión 15 — orquestación estricta y auth servicio-a-servicio ------------
# Token compartido backend de negocio -> servicio IA (cabecera X-Service-Token).
# Protege TODA la superficie del servicio IA salvo /health y /docs. Vacío =>
# middleware desactivado (local/tests); en cualquier despliegue real, ponle un
# valor. Genera uno con:  openssl rand -hex 32
AI_SERVICE_TOKEN=change-me

# Base de datos relacional del backend de negocio (servicio `postgres`).
POSTGRES_USER=estimator
POSTGRES_PASSWORD=change-me
POSTGRES_DB=estimator_web

# Base de datos vectorial del servicio IA (servicio `vector-db`, pgvector).
# El docker-compose.yml compone el DATABASE_URL completo a partir de estas tres.
VECTOR_DB_USER=estimator
VECTOR_DB_PASSWORD=change-me
VECTOR_DB_NAME=estimator

# Dentro de compose cada servicio se resuelve por su NOMBRE DE SERVICIO, no por
# localhost: dentro de un contenedor, localhost es ese mismo contenedor.
# docker-compose.yml ya fija este valor; se lista aquí por claridad.
ESTIMATOR_API_BASE_URL=http://ai-service:8000
```

`cp .env.example .env` y rellena en local. `.env` ya está en `.gitignore` — verifícalo.

### Paso 7 — Actualización de documentación (el rename hecho carne)

~60 ficheros referencian la nomenclatura vieja. Regla general: **comandos y nombres de servicio se
actualizan; evidencia histórica (salidas, trazas, prompts de terminal embebidos) no**. Un documento de
resultados de la S8 que muestra el prompt `estimador-cag-estimator-postgres=#` en una transcripción es un
registro de lo que pasó; el comando que lo produjo, encima, sí se actualiza.

Categorías, con el inventario real del repo:

1. **Docs vivos, in situ**:

   - `README.md` — estructura de carpetas (los `container_name` de la tabla de servicios), comandos
     (`docker compose run --rm api` → `docker compose run --rm ai-service`, `docker compose exec
     estimator-postgres` → `docker compose exec vector-db`), sección de arranque con el override de dev,
     y la nota de que la UI Streamlit ahora vive en el override.
   - `arquitectura-actual.md` — el diagrama (nodos `cliente-web`, `api`, `estimator-postgres`) y los
     comandos del arranque rápido.
   - `docs/*.md` — 14 ficheros: `ingesta-datos-sesion-06`, `sesion-8-live-indexacion-vectorial` (el más
     cargado: 34 referencias, casi todas `docker compose exec estimator-postgres psql`),
     `stress-test-cag`, `sesion-9-fundamentos-rag-tecnicas-recuperacion`,
     `sesion-10-busqueda-hibrida-reranking`, `sesion-10-multifuente`,
     `sesion-11-citacion-verificable-ragas`, `sesion-12-capa-agentica`,
     `sesion-13-grafo-langgraph`, `sesion-14-sistema-multi-agente`,
     `chunking-lab-y-ajustes-runtime-sesion-07`, `persistencia-pgvector-busqueda-semantica-sesion-08`,
     `evals-golden-dataset`, `patron-actor-critic-boss`.
   - `business-backend/README.md`, `ai-service/examples/session-12/README.md`,
     `ai-service/examples/session-13/README.md`, `ai-service/app/generation/rag/SANITY_CHECK.md`.
   - `.env.example` (Paso 6, incluido).

2. **Specs históricos** (`specs/sesion-2` … `sesion-14`, `proveedor-openai-compatible`): solo las líneas
   de comando y los nombres de servicio en prosa (`estimator-postgres` → `vector-db`, `api` →
   `ai-service`, `cliente-web` → `business-backend`). El resto del texto histórico no se toca: son
   documentos cerrados y su valor es ser fieles a lo que se decidió entonces.

3. **Docstrings y comentarios en código** (los que documentan comandos o URLs de servicio):

   - `scripts/`: `query_examples.py` (incluida la nota de que `http://api:8000` pasa a
     `http://ai-service:8000` — y la lección de que `container_name` no resuelve por DNS sigue
     aplicando), `build_task_corpus.py`, `compare.py`, `preflight_s06.py`, `demo_pii_s06.py`,
     `demo_cleaning_s06.py`, `run_agent_s12.py`, `run_graph_s13.py`, `run_supervisor_s14.py`,
     `eval_ragas_s11.py`, `eval_quality_s11.py`, y todo `scripts/rag_ops/` (`.py` y los `.sql`
     `01_hnsw.sql` / `99_reversion.sql`).
   - `app/config.py` (comentarios de `DATABASE_URL`), `app/domain/agent_estimation.py`,
     `app/generation/rag/` (los que mencionan `docker compose ... api`).
   - `tests/` con referencias en docstrings (`test_brief_extractor`, `test_task_hours`,
     `test_sessions_models`, `test_query_plan`, `test_hybrid_retrieval`).

La verificación del paso es un grep (está en el Checklist): ninguna aparición de `compose run --rm api`,
`compose exec api`, `estimator-postgres` o `estimador-cag-business-backend` fuera de los sitios declarados
legítimos (la clave del volumen `estimator_postgres_data`, la explicación del rename en los docs de la
S15 y la evidencia histórica embebida).

### Paso 8 — Tests

- `tests/test_service_token.py` — con `TestClient` sobre la app (o una app mínima con el middleware):
  setting con token ⇒ sin cabecera 401, cabecera mal 401, cabecera buena 200; `/health`, `/docs` y
  `/openapi.json` accesibles sin token; setting vacío ⇒ todo accesible sin cabecera. El test de "cabecera
  buena" usa un endpoint real barato (`/health` no vale — está exento; usa `/api/v1/context` o el que ya
  exista sin auth de capa 2).
- `business-backend/test/serviceToken.test.js` — con `fetch` stubbeado global: cada cliente HTTP construido
  con un token envía `X-Service-Token` en todas sus peticiones; construido sin token, no envía la
  cabecera (y no rompe).
- Los tests existentes no se tocan: `pytest`, `ruff`, `mypy` y `npm test` en verde es requisito, y el
  middleware desactivado por defecto en tests (sin `AI_SERVICE_TOKEN` en el entorno de test) es lo que
  garantiza que ninguna suite existente note la S15.

### Paso 9 — Verificación end-to-end y `docs/deployment-local.md`

El documento de despliegue local, con el comando de arranque y las cinco comprobaciones del enunciado
adaptadas a este repo:

```bash
# Arranque (estricto — el entregable):
cp .env.example .env   # rellena OPEN_AI_KEY y AI_SERVICE_TOKEN
docker compose up --build
```

1. `docker compose ps` muestra los cinco servicios arriba, con `business-backend`, `ai-service`,
   `postgres` y `vector-db` en estado `healthy` (`redis` también; el perfil `test` no corre).
2. `http://localhost:3000` sirve el wizard del backend de negocio desde el host.
3. El servicio IA **no** es accesible directamente desde el host: `curl http://localhost:8000/health`
   falla (no hay puerto publicado). Y desde dentro de la red, sin token tampoco:
   `docker compose exec business-backend node -e "fetch('http://ai-service:8000/api/v1/context').then(r=>console.log(r.status)).catch(e=>console.log('ERR'))"`
   imprime `401`.
4. Una estimación lanzada desde el wizard recorre el flujo completo: `business-backend → ai-service`
   (con `X-Service-Token` **y** el `X-API-Key` del router) → `vector-db` → respuesta. Úsala misma
   transcripción de siempre y comprueba que el resultado es coherente con el corpus persistido.
5. `docker compose down && docker compose up` y el sistema vuelve a funcionar sin pasos manuales: el
   corpus sigue (verifica el `count(*)` de chunks del Paso de requisitos — el volumen conservó los datos
   pese al rename), las migraciones se re-aplican idempotentes y la estimación de la comprobación 4 se
   repite.

El documento incluye la topología, la tabla de puertos estricto/dev, cómo levantar el override de
desarrollo, y una nota final: "el paso siguiente es el despliegue en cloud del directo".

## Entregables

- `docker-compose.yml` estricto (rename, frontera de puertos, credenciales por `.env`, healthchecks,
  volúmenes conservados) y `docker-compose.dev.yml` (override con puertos, mounts, hot reload y la UI
  Streamlit).
- `app/config.py` con `ai_service_token`; middleware en `app/api/security.py` + registro en
  `app/main.py` + warning de arranque sin token.
- `business-backend`: `GET /health`, `AI_SERVICE_TOKEN` en `config.js`, helper `buildApiHeaders` y los ocho
  clientes enviando la cabecera.
- `.env.example` con la sección de la Sesión 15 (sin valores reales).
- `tests/test_service_token.py` y `business-backend/test/serviceToken.test.js`.
- `docs/deployment-local.md` con el arranque y las cinco comprobaciones.
- Documentación actualizada al rename (Paso 7): README, `arquitectura-actual.md`, `docs/*.md`,
  `specs/*.md`, READMEs de `examples/`, `SANITY_CHECK.md`, docstrings de `scripts/`, `app/` y `tests/`.

## Criterios de aceptación

Con el `.env` relleno y desde la raíz del repo, en orden:

- [ ] `docker compose up --build` levanta los cinco servicios del estricto; `docker compose ps` los
      muestra `healthy` (incluido `business-backend`, gracias a su `/health` nuevo).
- [ ] `business-backend` es el único servicio con `ports:`: `curl http://localhost:8000` falla desde el
      host, y `curl http://localhost:5433`/`6379` también.
- [ ] Desde dentro de la red, una petición al servicio IA **sin** `X-Service-Token` responde 401 (salvo
      `/health` y `/docs`); con el token, pasa a la capa 2 (`X-API-Key` por router, S9).
- [ ] Una estimación end-to-end desde `http://localhost:3000` funciona y devuelve un resultado coherente
      con el corpus: `business-backend → ai-service → vector-db → respuesta`.
- [ ] `docker compose down && docker compose up` (sin `-v`) conserva el corpus: el `count(*)` de chunks
      es el mismo que antes del rename, y no hay ningún paso manual entre el `down` y la estimación
      siguiente.
- [ ] `docker compose -f docker-compose.yml -f docker-compose.dev.yml up` publica 8000/8501/5432/5433/
      6379/8001 y la UI Streamlit vuelve a estar disponible.
- [ ] Desde `ai-service/`, `uv run pytest`, `ruff check .`, `ruff format --check .` y `uv run mypy app
      frontend` en verde; desde `business-backend/`, `npm test` en verde, sin tocar tests existentes.
- [ ] El grep del Checklist no encuentra comandos muertos: ninguna aparición nueva de
      `compose run --rm api`, `compose exec api`, `estimator-postgres` o `cliente-web` fuera de los
      sitios declarados legítimos.
- [ ] `docs/deployment-local.md` existe, con el arranque y las cinco comprobaciones pasadas de verdad
      (con sus salidas reales, no redactadas).

## Checklist de verificación

- [ ] El volumen se llama `estimator_postgres_data` aunque el servicio sea `vector-db` — renombrarlo
      habría creado un volumen vacío y perdido el corpus.
- [ ] Ninguna credencial de base de datos vive en el `docker-compose.yml`: solo `${POSTGRES_*}` y
      `${VECTOR_DB_*}` con defaults de desarrollo como fallback.
- [ ] El `/health` del servicio IA no llama al LLM (lleva así desde la S2) y el nuevo de
      `business-backend` no toca ni Postgres ni el servicio IA.
- [ ] El middleware usa `secrets.compare_digest`, devuelve 401 con el mismo shape de `detail` que el
      resto del servicio, y exime exactamente `/health`, `/docs`, `/redoc` y `/openapi.json`.
- [ ] `AI_SERVICE_TOKEN` vacío ⇒ middleware desactivado **y** warning al arranque: cómodo en local,
      ruidoso en producción.
- [ ] El `X-API-Key` por router de S9 sigue intacto: el token es la capa 1, no un reemplazo.
- [ ] `ui` (Streamlit) no existe en el compose estricto y sí en el override; `profiles: ["test"]` sigue
      en el estricto.
- [ ] `depends_on` con `condition: service_healthy` en toda la cadena: `business-backend` espera a
      `postgres` y `ai-service`; `ai-service` espera a `redis` y `vector-db`.
- [ ] La actualización de docs no tocó evidencia histórica: las salidas embebidas de sesiones pasadas
      siguen mostrando los nombres de entonces; solo los comandos y la prosa referencial cambiaron.
- [ ] `grep -rn "compose run --rm api\|compose exec api\|estimator-postgres\|cliente-web" README.md docs/
      specs/ ai-service/ business-backend/` solo devuelve hits legítimos: la clave del volumen, la
      explicación del rename en docs de la S15 y evidencia embebida.
- [ ] La rama es `feature/pre-session-15` y el PR apunta a `main`.

## Documentación de referencia

- Spec de la Sesión 14 (supervisor multi-agente, el último estado funcional del repo):
  [`sesion-14-sistema-multi-agente-supervisor-hitl.md`](./sesion-14-sistema-multi-agente-supervisor-hitl.md)
- Documento de resultados de la Sesión 14:
  [`../docs/sesion-14-sistema-multi-agente.md`](../docs/sesion-14-sistema-multi-agente.md)
- Spec de la Sesión 8 (por qué `estimator-postgres` existe y está separado de `postgres`):
  [`sesion-8-persistencia-pgvector-busqueda-semantica.md`](./sesion-8-persistencia-pgvector-busqueda-semantica.md)
- Docker Compose — networking (DNS por nombre de servicio):
  https://docs.docker.com/compose/how-tos/networking/
- Docker Compose — merges de múltiples ficheros (el override de desarrollo):
  https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/
- Dockerfile — best practices (caché de capas, usuario no root — ya aplicadas en el repo):
  https://docs.docker.com/build/building/best-practices/

## Nota

**Qué es nuestro (y por qué).** El repo de referencia llega a la S15 con un repo de dos carpetas
(`ai-service/`, `business-backend/`) que reorganiza y un backend Rails. Aquí el backend de negocio es
Node/Express (no Rails) y, en la primera versión de esta sesión, el rename fue solo de servicios compose
sin mover carpetas. Se corrigió después: para que carpeta y servicio sean coherentes, el proyecto Python
entero se mueve a `ai-service/` y `cliente-web/` se renombra a `business-backend/`. Lo único que no se
copia de la referencia es su aplanada de `include:` de compose (aquí el compose ya existe desde la S6 y
arranca desde la raíz sin subproyectos que incluir). De la referencia se toman las ideas — el compose
estricto como entregable con la frontera de puertos, el override de desarrollo como comodidad
explícitamente señalada como "no es la referencia de producción", el token de servicio con `/health`
exento y su aviso de `openssl rand -hex 32` — y se reescriben sobre los nombres, stacks y contratos de
este repo. Las dos divergencias documentadas con el enunciado: `postgres` y `vector-db` siguen siendo
dos contenedores (aquí mezclarlos desharía la decisión de aislamiento de la S6/S8), y el token vacío
desactiva el middleware en vez de tumbar el servicio (la postura inversa de las API keys de S9 es
deliberada: esas protegen superficies de dinero; este protege una frontera de red que en local no
existe).

**Lo que NO hay que hacer.** No renombres el volumen `estimator_postgres_data` ni uses `docker compose
down -v` "para limpiar": el corpus de embeddings está pagado y la comprobación 5 existe para demostrar
que sobrevive. No publiques "temporalmente" el 8000 o el 5433 en el estricto para depurar: para eso
existe el override, y la comprobación 3 verifica exactamente que esos puertos no existen. No pongas el
healthcheck del servicio IA a comprobar el LLM o la base vectorial: un healthcheck caro convierte un
fallo transitorio en un `unhealthy` que arrastra el `depends_on` de todo el stack. No llames al servicio
IA por `localhost` desde el backend de negocio (dentro de un contenedor, localhost es ese contenedor) ni
por `container_name` (no resuelve por DNS dentro de la red de compose): nombre de servicio, siempre. No
toques los Dockerfiles ni la lógica de negocio: esta sesión es orquestación y frontera. Y no dejes ni un
comando muerto en la documentación: si el Paso 7 parece mucho, es porque el rename sin documentación
actualizada es la mitad del trabajo sin hacer.

**La trampa de la sesión.** Hay tres, y las tres son silenciosas. La primera: el volumen. Renombrar el
servicio es tentador hacerlo "completo" — servicio, container_name y volumen — y el compose no se queja:
levantaría todo, las migraciones correrían sobre una base vacía, y solo fallaría la primera estimación
("no hay precedente para este componente"), cuando el coste (re-ingestar el corpus, re-pagar embeddings)
ya está facturado. La segunda: el orden de los middlewares. El comentario de Logfire en `app/main.py`
existe porque `instrument_fastfire` parchea la pila con el primer evento ASGI; declarar el middleware
del token **antes** del `request_context` (o fuera del patrón `@app.middleware("http")`) deja los 401 sin
`X-Request-ID` y, peor, puede saltarse la instrumentación — y los tests no lo ven porque comprueban
códigos de estado, no cabeceras. La tercera: `condition: service_healthy` sin healthcheck en
`business-backend` (el estado actual del repo) hace que el compose espere para siempre — o peor, con
`service_started`, que el wizard reciba la primera petición antes de que las migraciones del servicio IA
hayan corrido. La cadena de `depends_on` solo es tan fuerte como el healthcheck más débil.
