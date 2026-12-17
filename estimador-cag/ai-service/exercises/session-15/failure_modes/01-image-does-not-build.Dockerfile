# FAILURE MODE 1 — la imagen no compila.
#
# Síntoma (verbatim, y el error de Docker más común que existe):
#   ERROR: failed to solve: failed to compute cache key: failed to calculate
#   checksum of ref ...: "/ai-service/pyproject.toml": not found
#
# Causa: EL CONTEXTO DE BUILD, que es la trampa del monorepo. Este Dockerfile
# escribe sus rutas como si el contexto fuera la raíz del repositorio:
#
#     COPY ai-service/pyproject.toml ./
#
# ...pero compose lo construye con `build: ./ai-service`, así que el contexto ES
# ai-service/ y la ruta resuelve a ai-service/ai-service/pyproject.toml, que no
# existe. Docker no ve nada fuera del contexto, así que no hay escapatoria `../`.
#
# Dos salidas, y el repo elige la primera:
#   a) Contexto = el directorio del servicio, rutas relativas a él (build: ./ai-service)
#   b) Contexto = la raíz, cada ruta prefijada (context: . + dockerfile:
#      ai-service/Dockerfile) — solo si la imagen debe alcanzar ficheros compartidos.
#
# Segundo defecto, más silencioso: `COPY . .` va ANTES de instalar dependencias,
# así que cada cambio de fuente invalida la capa y reinstala torch. Este sí
# "compila" — es solo inutilmente lento, que es como sobrevive hasta producción.
#
# Reproduce (desde ai-service/):
#   docker build -f exercises/session-15/failure_modes/01-image-does-not-build.Dockerfile .
#
# Compara con el ai-service/Dockerfile real.
FROM python:3.12-slim

WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# ROTO: el código se copia primero...
COPY . .
# ROTO: ...y las rutas escritas para el contexto equivocado
COPY ai-service/pyproject.toml ai-service/uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
