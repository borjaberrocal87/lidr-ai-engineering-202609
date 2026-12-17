# CI/CD — del push al despliegue (Sesión 15)

El pipeline vive en `.github/workflows/ci.yml` y se dispara en `push` a
`main`/`feature/**` y en pull requests. El flujo completo es:

```
quality ──┐
test ─────┤
web ──────┼──▶ contract ──▶ build (GHCR) ──▶ deploy (gateado)
          │
          └──▶ docker (smoke test)
```

## Los stages

| Job | Qué hace | Cuándo |
|---|---|---|
| `quality` | `ruff` + `mypy app frontend` en ai-service | siempre |
| `test` | `pytest -v` (incluye validación de estructura) | siempre |
| `web` | `npm ci` + `build:css` + `npm test` del backend Node | siempre |
| `contract` | `scripts/check_contract.py` valida las 36 rutas consumidas contra la app FastAPI | siempre |
| `docker` | build de las imágenes + suite dentro de la imagen + smoke test de `/health` | siempre |
| `build` | construye ambas imágenes y publica en GHCR | build siempre; **push** solo en `main` |
| `deploy` | SSH a la instancia, `pull` de las imágenes por SHA, `up -d` y verificación HTTPS | solo `main` + `CD_ENABLED` |

## Imágenes publicadas (GHCR)

El job `build` publica dos imágenes en `ghcr.io/<owner>/`:

- `estimador-ai-service` — con `target: runtime` (load-bearing: sin él se
  publicaría la etapa `builder` con las dev-deps).
- `estimador-business-backend` — `NODE_ENV=production` ya va fijado en su
  `Dockerfile`.

Cada push a `main` publica `:latest` y `:<sha>`. El `deploy` usa `:<sha>`, que
es lo que hace posible el rollback: volver atrás es apuntar a otra etiqueta, no
reconstruir nada.

## Gate del deploy

El job `deploy` solo corre si se cumplen las tres condiciones:

```
github.ref == 'refs/heads/main' && github.event_name == 'push' && vars.CD_ENABLED == 'true'
```

La infraestructura está preparada pero **desactivada por defecto**: hasta que no
exista la instancia real, `CD_ENABLED` no está definida y nada se despliega.

### Variables y secretos necesarios (Settings > Secrets and variables > Actions)

| Nombre | Tipo | Valor |
|---|---|---|
| `EC2_SSH_KEY` | secret | Clave privada SSH de la instancia |
| `APP_HOST` | variable | IP pública / Elastic IP |
| `APP_USER` | variable | Usuario de la instancia (p. ej. `ubuntu`) |
| `CD_ENABLED` | variable | `true` para desplegar |

El namespace de GHCR se resuelve solo (`github.repository_owner`), y el token de
autenticación es el `GITHUB_TOKEN` del workflow (permiso `packages: write`).

## Cómo reproducir el entorno de CI en local

```bash
# Servicio IA (calidad + tests + contrato)
cd ai-service
uv sync --frozen
uv run ruff check . && uv run ruff format --check .
uv run mypy app frontend
uv run pytest -v
uv run python scripts/check_contract.py

# Backend de negocio
cd ../business-backend
npm ci
npm run build:css
npm test
```

## El despliegue en la instancia

Ver [`deploy-ec2.md`](deploy-ec2.md) para el aprovisionamiento (`bootstrap.sh`),
la unit de systemd y el `docker-compose.prod.yml` con Caddy como única frontera
pública.
