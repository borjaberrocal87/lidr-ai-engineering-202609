# Despliegue en una instancia (EC2 / VPS)

Sesión 15. La infraestructura está **preparada pero gateada**: nada se despliega
hasta que la instancia exista y `CD_ENABLED` esté activa en el repo (ver
[`ci-cd.md`](ci-cd.md)).

## Arquitectura del despliegue

```
internet ──▶ Caddy (80/443, TLS Let's Encrypt)
                │  reverse_proxy
                ▼
         business-backend (Node, SIN ports publicados)
                │  X-Service-Token
                ▼
            ai-service ──▶ vector-db (pgvector)
             (FastAPI)     redis (cachés CAG)
```

La frontera se sostiene sobre tres capas independientes: security group de AWS,
`ufw` en la instancia y `docker-compose.prod.yml` (solo Caddy declara `ports:`).

## Provisionamiento (una sola vez)

```bash
ssh ubuntu@<host> 'bash -s' < deploy/bootstrap.sh
```

`bootstrap.sh` es idempotente e instala: Docker Engine + plugin compose, límite
de tamaño de logs del daemon, un swapfile de 2 GB, el firewall `ufw` (solo 22/80/
443) y actualizaciones de seguridad desatendidas. Requiere Ubuntu 24.04 y un
disco >= 30 GB (las imágenes son ~5 GB).

## Primer arranque manual

```bash
# 1. Copia el repo y el .env (NUNCA desde git)
scp -r . ubuntu@<host>:/opt/estimador/
scp .env.prod ubuntu@<host>:/opt/estimador/.env
ssh ubuntu@<host> 'chmod 600 /opt/estimador/.env'

# 2. El .env necesita al menos: APP_DOMAIN, IMAGE_OWNER, AI_SERVICE_TOKEN,
#    OPEN_AI_KEY/ANTHROPIC_API_KEY, POSTGRES_* y VECTOR_DB_*

# 3. El registro A debe apuntar a la Elastic IP ANTES del primer arranque
#    (Let's Encrypt no emite certs para *.amazonaws.com)

# 4. Restaura el corpus vectorial (embeddings ya pagados)
ssh ubuntu@<host> 'cd /opt/estimador && ./scripts/restore_corpus.sh /tmp/corpus.dump'

# 5. Instala y arranca la unit de systemd
ssh ubuntu@<host> 'sudo cp /opt/estimador/deploy/estimator.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now estimator'

# 6. Verifica
curl -fsS https://<APP_DOMAIN>/health
```

## El corpus vectorial

`scripts/dump_corpus.sh` vuelca la base `vector-db` completa (schema + datos +
tabla de versión de alembic) a un `.dump` formato custom. `restore_corpus.sh` la
restaura y crea la extensión `pgvector` antes. Existir para no re-embeddar: los
embeddings ya están pagados; transportarlos no cuesta nada.

## Operación

```bash
sudo systemctl status estimator     # estado
sudo systemctl restart estimator    # redesplegar manualmente
journalctl -u estimator -f          # logs
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

## Rollback

El pipeline despliega por SHA (`IMAGE_TAG=<sha>`). Volver atrás es apuntar a otra
etiqueta en el `.env` de la instancia y reiniciar:

```bash
IMAGE_TAG=<sha-anterior> docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --remove-orphans
```

## Notas de producción ya aplicadas

- **`ports: !reset []`** en `docker-compose.prod.yml`: compose fusiona listas,
  no las sustituye; sin el `!reset` el 3000 seguiría publicado.
- **Healthcheck de Caddy** comprueba que ambos puertos escuchan (`nc -z`), no un
  `wget --spider http://localhost:80` que sigue el 308 a `https://localhost` sin
  certificado y deja el proxy `unhealthy` para siempre.
- **`target: runtime`** en la imagen del servicio IA: sin él se publica el
  builder con las dev-deps.
- **`COPY --chown`** en el Dockerfile del servicio IA (evita que el venv se
  duplique en la imagen por reescritura de overlayfs).
