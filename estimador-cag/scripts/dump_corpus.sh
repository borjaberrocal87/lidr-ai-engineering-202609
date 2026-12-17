#!/usr/bin/env bash
#
# Sesión 15 — exporta el corpus vectorial para que un despliegue nuevo no tenga
# que re-embedirlo.
#
# POR QUÉ EXISTE. Una instancia EC2 nueva arranca con un volumen pgvector vacío.
# Re-ingestar el corpus significa re-embeddar los chunks de tareas, presupuestos,
# transcripciones y docs técnicos — dinero real, varios minutos, y una
# OPENAI_API_KEY en la máquina. Los embeddings ya están pagados; transportarlos
# no cuesta nada.
#
# Vuelca TODA la base (esquema + datos + la tabla de versión de alembic), así
# que la instancia restaurada también sabe qué migraciones tiene aplicadas.
#
#     ./scripts/dump_corpus.sh                    # -> backups/corpus-<date>.dump
#     ./scripts/dump_corpus.sh /tmp/corpus.dump
#
# El dump es formato custom (-Fc): comprimido y restaurable.

set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
SERVICE="${SERVICE:-vector-db}"
DB_USER="${VECTOR_DB_USER:-estimator}"
DB_NAME="${VECTOR_DB_NAME:-estimator}"

OUT="${1:-backups/corpus-$(date +%Y%m%d-%H%M%S).dump}"
mkdir -p "$(dirname "$OUT")"

echo "[dump] ${SERVICE} :: ${DB_NAME} -> ${OUT}"

if ! docker compose -f "${COMPOSE_FILE}" ps --status running --services 2>/dev/null | grep -qx "${SERVICE}"; then
    echo "[dump] ERROR: el servicio '${SERVICE}' no está corriendo." >&2
    echo "[dump] Arranca primero:  docker compose up -d ${SERVICE}" >&2
    exit 1
fi

# -Fc  formato custom (comprimido, restaurable selectivamente)
# --no-owner / --no-privileges: los nombres de rol difieren entre entornos, y un
# dump que insista en su owner original falla al restaurar en cualquier otro.
docker compose -f "${COMPOSE_FILE}" exec -T "${SERVICE}" \
    pg_dump -U "${DB_USER}" -d "${DB_NAME}" -Fc --no-owner --no-privileges \
    > "${OUT}"

SIZE=$(du -h "${OUT}" | cut -f1)
echo "[dump] Hecho: ${OUT} (${SIZE})"
echo
echo "Cópialo a la instancia y restaura:"
echo "    scp ${OUT} ubuntu@\$EC2_HOST:/tmp/corpus.dump"
echo "    ssh ubuntu@\$EC2_HOST 'cd /opt/estimador && ./scripts/restore_corpus.sh /tmp/corpus.dump'"
