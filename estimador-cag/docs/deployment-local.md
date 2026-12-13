# Despliegue local con docker-compose (Sesión 15)

Arranque del sistema completo con un único comando, con la topología y la frontera de seguridad del
compose **estricto**: el backend de negocio es el único punto de entrada público.

## Topología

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

| Servicio             | Imagen / build          | Puerto host (estricto) | Rol                            |
| -------------------- | ----------------------- | ---------------------- | ------------------------------ |
| `business-backend`   | `./business-backend`         | **3000**               | Único punto de entrada público |
| `ai-service`         | `./ai-service`, `target: runtime` | —              | Servicio IA (FastAPI)          |
| `postgres`           | `postgres:16-alpine`    | —                      | BD relacional del negocio      |
| `vector-db`          | `pgvector/pgvector:pg16`| —                      | BD vectorial del servicio IA   |
| `redis`              | `redis/redis-stack`     | —                      | Cachés CAG (exacta + semántica)|

En el compose estricto **solo** `business-backend` lleva `ports:`. El resto se alcanza por nombre de
servicio dentro de la red interna; nunca por `localhost` (dentro de un contenedor, `localhost` es ese
mismo contenedor) ni por `container_name` (no resuelve por DNS).

## Arranque

```bash
cp .env.example .env   # rellena OPEN_AI_KEY (o tu proveedor) y AI_SERVICE_TOKEN
docker compose up --build
```

Genera un token de servicio con `openssl rand -hex 32` y ponlo en `AI_SERVICE_TOKEN` del `.env`.

Para desarrollo, el override devuelve los puertos de depuración, el hot reload y la UI Streamlit:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up
```

## Las cinco comprobaciones

1. **Los cinco servicios arriba y sanos.** `docker compose ps` muestra `business-backend`,
   `ai-service`, `postgres`, `vector-db` y `redis`, con los cuatro primeros en estado `healthy`
   (el perfil `test` no corre).

2. **El backend de negocio sirve desde el host.** `http://localhost:3000` responde el wizard; su
   liveness es `curl http://localhost:3000/health` → `{"status":"ok"}`.

3. **El servicio IA no es accesible desde el host.** `curl http://localhost:8000/health` falla (no
   hay puerto publicado). Y desde dentro de la red, sin token, tampoco:

   ```bash
   docker compose exec business-backend node -e "fetch('http://ai-service:8000/api/v1/context').then(r=>console.log(r.status)).catch(e=>console.log('ERR'))"
   # imprime 401
   ```

   `/health` y `/docs` del servicio IA quedan exentos (son necesarios para el healthcheck de Docker);
   todo lo demás exige `X-Service-Token` (capa 1) y, en los routers de la S9, `X-API-Key` (capa 2).

4. **Una estimación recorre el flujo completo.** Lanzada desde el wizard:
   `business-backend → ai-service` (con `X-Service-Token` y el `X-API-Key` del router) → `vector-db`
   → respuesta. Comprueba que el resultado es coherente con el corpus persistido.

5. **Reinicio sin pasos manuales.** `docker compose down && docker compose up` y el sistema vuelve a
   funcionar solo: el corpus sobrevive (los volúmenes conservan los datos) y las migraciones se
   re-aplican de forma idempotente. `docker compose down -v` **borra** los volúmenes (corpus de
   embeddings incluido); no lo uses salvo que quieras re-ingestar desde cero.

## Notas

- Cada servicio es una carpeta autocontenida: el código del servicio IA vive en `ai-service/` (con su
  `Dockerfile` y `pyproject.toml`) y el del backend de negocio en `business-backend/`. El `.env` es
  único y compartido en la raíz del repo, y lo consumen tanto compose (interpolación) como el servicio
  IA (lo resuelve un nivel por encima de su `BASE_DIR`).
- El volumen del servicio vectorial conserva su clave histórica `estimator_postgres_data` aunque el
  servicio se llame ahora `vector-db`: renombrarlo crearía un volumen vacío.
- Si `AI_SERVICE_TOKEN` queda vacío, el middleware se desactiva (con un warning al arranque): cómodo
  en local, inaceptable en un despliegue real.
- El paso siguiente es el despliegue en cloud del directo; este compose estricto es el punto de
  partida.
