#!/usr/bin/env bash
#
# Sesión 15 — restaura el corpus vectorial en una instancia desplegada.
#
# Corre contra la BASE DE DATOS, no contra la API HTTP, y es deliberado: los
# endpoints de ingesta exigen el X-Service-Token (no están exentos), los scripts
# de ingesta no lo envían, y pasar por la API re-embeddaría todo igualmente.
# Restaurar copia los vectores que ya están pagados.
#
#     ./scripts/restore_corpus.sh /tmp/corpus.dump
#
# Bastante idempotente para re-ejecutar: --clean borra los objetos antes de
# recrearlos. NO toca la base de datos del backend de negocio, solo el store
# vectorial.

set -euo pipefail

DUMP="${1:?usage: restore_corpus.sh <file.dump>}"
COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.yml -f docker-compose.prod.yml}"
SERVICE="${SERVICE:-vector-db}"
DB_USER="${VECTOR_DB_USER:-estimator}"
DB_NAME="${VECTOR_DB_NAME:-estimator}"

[ -f "${DUMP}" ] || { echo "[restore] ERROR: no existe el fichero: ${DUMP}" >&2; exit 1; }

echo "[restore] ${DUMP} -> ${SERVICE} :: ${DB_NAME}"

# shellcheck disable=SC2086
if ! docker compose ${COMPOSE_FILES} ps --status running --services 2>/dev/null | grep -qx "${SERVICE}"; then
    echo "[restore] ERROR: el servicio '${SERVICE}' no está corriendo." >&2
    exit 1
fi

# pgvector debe existir ANTES de restaurar: el dump contiene columnas de tipo
# `vector`, y Postgres no puede crearlas sin la extensión. En este despliegue la
# extensión llega normalmente vía la migración alembic 0002, pero la restauración
# puede ejecutarse antes de que el servicio IA haya arrancado.
echo "[restore] Asegurando que la extensión pgvector está presente"
# shellcheck disable=SC2086
docker compose ${COMPOSE_FILES} exec -T "${SERVICE}" \
    psql -U "${DB_USER}" -d "${DB_NAME}" -c 'CREATE EXTENSION IF NOT EXISTS vector;'

echo "[restore] Restaurando (esto borra y recrea los objetos existentes)"
# --clean --if-exists: re-ejecutable.
# --no-owner: los nombres de rol difieren entre entornos.
# El estado de salida se comprueba de forma laxa a propósito: pg_restore reporta
# no-cero por avisos benignos (p. ej. "extension already exists"), que abortarían
# el `set -e`.
# shellcheck disable=SC2086
if docker compose ${COMPOSE_FILES} exec -T "${SERVICE}" \
        pg_restore -U "${DB_USER}" -d "${DB_NAME}" --clean --if-exists --no-owner \
        < "${DUMP}"; then
    echo "[restore] pg_restore terminó limpio"
else
    echo "[restore] pg_restore reportó avisos — verificando el resultado"
fi

echo
echo "[restore] Verificación:"
# shellcheck disable=SC2086
docker compose ${COMPOSE_FILES} exec -T "${SERVICE}" \
    psql -U "${DB_USER}" -d "${DB_NAME}" -c \
    "SELECT 'documents' AS tabla, count(*) FROM documents
     UNION ALL SELECT 'chunks', count(*) FROM chunks;"

echo "[restore] Hecho. Si los contadores son cero, el dump estaba vacío o se restauró en otro sitio."
